"""Configuration: credentials, choice of the supply (electricity or gas), re-authentication, prices and additional
costs."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlowWithReload,
    SubentryFlowResult,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import PlenitudeAuthError, PlenitudeClient, PlenitudeError, PlenitudeSessionExpired, Supply, safe_error
from .bands import PRICE_FIELDS, PRICE_MODE, PRICE_MODES, PRICE_NONE, PRICE_SINGLE
from .const import (
    COMMODITY_GAS,
    COMMODITY_POWER,
    CONF_COMMODITY,
    CONF_SUPPLY,
    DOMAIN,
    GAS_C,
    GAS_C_DEFAULT,
    GAS_C_RANGE,
    GAS_PCS,
    GAS_PCS_DEFAULT,
    GAS_PCS_RANGE,
    GAS_UNIT,
    GAS_UNIT_KWH,
    GAS_UNIT_M3,
    GAS_UNITS,
    supply_key,
)
from .const import VERSION as INTEGRATION_VERSION
from .coordinator import PlenitudeConfigEntry, commodity
from .costs import (
    COST_AMOUNT,
    COST_EXEMPT,
    COST_KIND,
    COST_KINDS,
    COST_NAME,
    COST_POWER,
    COST_SUBENTRY,
    KIND_MONTHLY,
    KIND_PER_KW_MONTHLY,
    KIND_PER_KWH,
    KIND_PERCENT,
    CostItem,
    format_number,
    parse_number,
)
from .texts import text

_LOGGER = logging.getLogger(__name__)

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
        ),
    }
)
# Numbers are typed as text and read by ``costs.parse_number``: a number field of the browser treats the decimal
# comma in its own way (refused, or lost, depending on the browser), while here "9,15" and "9.15" are the same and
# anything ambiguous gets a clear error.
PRICE_SELECTOR = TextSelector(TextSelectorConfig(suffix="€/kWh"))
GAS_PRICE_SELECTOR = TextSelector(TextSelectorConfig(suffix="€/Smc"))
# Gas has no bands: no price or a single price per Smc.
GAS_PRICE_MODES = (PRICE_NONE, PRICE_SINGLE)
PRICE_RANGE = (0.0, 10.0)
AMOUNT_RANGE = (-100000.0, 100000.0)  # negative for discounts and bonuses
POWER_RANGE = (0.1, 999.0)
PERCENT_RANGE = (-100.0, 100.0)
# A cost in two steps: name and kind, then the amount in the unit of the kind (euro, euro per kWh, euro per kW and
# the power, percent) and, for everything but the percentages, whether the percentages apply to it.
COST_SCHEMA = vol.Schema(
    {
        vol.Required(COST_NAME): TextSelector(),
        vol.Required(COST_KIND): SelectSelector(
            SelectSelectorConfig(options=list(COST_KINDS), mode=SelectSelectorMode.DROPDOWN, translation_key=COST_KIND)
        ),
    }
)
UNITS = {KIND_PER_KWH: "€/kWh", KIND_PER_KW_MONTHLY: "€/kW", KIND_PERCENT: "%"}
# Second step of each kind: its own texts (``step.<id>`` in the translations).
AMOUNT_STEPS = {KIND_PER_KW_MONTHLY: "per_kw", KIND_PERCENT: "percent"}


def _unit(kind: str, gas: bool) -> str:
    """Unit of the amount of a cost: the costs "per kWh" of a gas supply are per Smc."""
    return "€/Smc" if gas and kind == KIND_PER_KWH else UNITS.get(kind, "€")


def _amount_schema(kind: str, gas: bool = False) -> vol.Schema:
    fields: dict[Any, Any] = {vol.Required(COST_AMOUNT): TextSelector(TextSelectorConfig(suffix=_unit(kind, gas)))}
    if kind == KIND_PER_KW_MONTHLY:
        fields[vol.Required(COST_POWER)] = TextSelector(TextSelectorConfig(suffix="kW"))
    if kind != KIND_PERCENT:
        fields[vol.Required(COST_EXEMPT, default=False)] = BooleanSelector()
    return vol.Schema(fields)


async def _usable_supplies(hass: HomeAssistant, email: str, password: str) -> tuple[list[Supply], list[Supply]]:
    """Log in with a throw-away session and return the supplies with the consumption analysis, and those without it
    (skipped: the flow tells the user why they are not offered)."""
    session = async_create_clientsession(hass, auto_cleanup=False, cookie_jar=aiohttp.CookieJar())
    try:
        client = PlenitudeClient(session)
        account = None
        try:
            await client.login(email, password)
            account = await client.get_account()
            supplies = []
            for billing in await client.get_accounts(account):
                supplies += await client.get_supplies(billing)
        finally:
            # Close the throw-away login: the integration opens its own one when the entry is set up.
            await client.logout(account)
    finally:
        session.detach()  # the connector is shared with Home Assistant: detach, do not close
    usable = [s for s in supplies if s.code and s.contract_id and s.house_id]
    skipped = [s for s in supplies if s.code and s not in usable]
    if skipped:
        # What the account has, without its codes: enough for a bug report.
        _LOGGER.warning(
            "Plenitude %s: %s; supplies of the account: %s",
            INTEGRATION_VERSION,
            "supplies without the consumption analysis skipped"
            if usable
            else "no supply with the consumption analysis "
            "(electricity: Energy Tracker in the Plenitude app, 2G meter only)",
            ", ".join(s.summary() for s in supplies) or "none",
        )
    elif not usable:
        _LOGGER.warning("Plenitude %s: the account has no supply", INTEGRATION_VERSION)
    return usable, skipped


def _commodity(supply: Supply) -> str:
    return COMMODITY_GAS if supply.is_gas else COMMODITY_POWER


def _label(supply: Supply, lang: str) -> str:
    code = f"{'PDR' if supply.is_gas else 'POD'} …{supply.code[-4:]}"
    name = text(lang, "gas_title" if supply.is_gas else "title")
    return f"{name}: {supply.address} ({code})" if supply.address else f"{name} ({code})"


def _skipped_reason(supply: Supply) -> str:
    if supply.analysis is not False:
        return "skipped_not_yet"
    return "skipped_no_analysis" if supply.is_gas else "skipped_no_analysis_power"


def _skipped_text(skipped: list[Supply], lang: str) -> str:
    """The supplies not offered and why, one per line, empty without them. Only a list entry without the analysis
    (``flagMidori`` false) says why; the others may be new supplies waiting for a reading or skipped for other reasons
    (no entry in the energy profile, an error of the portal), so their text says what is seen, not what will happen.
    For electricity it also says how to get the analysis: Energy Tracker, the service of Plenitude with Midori, which
    is for electricity with a 2G meter only."""
    if not skipped:
        return ""
    lines = [text(lang, "skipped")] + [f"- {_label(s, lang)}: {text(lang, _skipped_reason(s))}" for s in skipped]
    return "\n\n" + "\n".join(lines)


class PlenitudeConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._credentials: dict[str, str] = {}
        self._supplies: list[Supply] = []
        self._skipped: list[Supply] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: PlenitudeConfigEntry) -> PlenitudeOptionsFlow:
        return PlenitudeOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {COST_SUBENTRY: CostSubentryFlow}

    async def _check(self, email: str, password: str) -> tuple[list[Supply], str | None]:
        self._skipped = []  # not those of an earlier attempt
        try:
            supplies, self._skipped = await _usable_supplies(self.hass, email, password)
        except PlenitudeAuthError as err:
            _LOGGER.warning("Plenitude %s: login refused by Plenitude: %s", INTEGRATION_VERSION, safe_error(err))
            if err.rate_limited:
                return [], "too_many_requests"  # not a wrong password: entering it again would not help
            return [], "invalid_auth" if err.needs_user else "cannot_connect"
        except PlenitudeSessionExpired as err:
            # Login accepted, but the customer area refuses the data of the account (HTTP 401 from the services of
            # the account; on 2026-11-22 the cause was the cookie paths, see api._fix_cookie_paths). The login was
            # closed anyway.
            _LOGGER.warning(
                "Plenitude %s: login accepted, but the customer area refused the account data: %s",
                INTEGRATION_VERSION,
                safe_error(err),
            )
            return [], "portal_refused"
        except (PlenitudeError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.warning("Plenitude %s: cannot reach the customer area: %s", INTEGRATION_VERSION, safe_error(err))
            return [], "cannot_connect"
        except Exception:
            _LOGGER.exception("Plenitude %s: unexpected error during the login", INTEGRATION_VERSION)
            return [], "unknown"
        if not supplies:
            return [], "supplies_not_ready" if self._skipped else "no_supplies"
        return supplies, None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            supplies, error = await self._check(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if error:
                errors["base"] = error
            else:
                self._credentials = {CONF_EMAIL: user_input[CONF_EMAIL], CONF_PASSWORD: user_input[CONF_PASSWORD]}
                self._supplies = supplies
                if len(supplies) == 1 and not self._skipped:
                    return await self._create(supplies[0], multiple=False)
                # With skipped supplies the choice is shown also for a single one: it says why the others are missing.
                return await self.async_step_supply()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(CREDENTIALS_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"skipped": _skipped_text(self._skipped, self.hass.config.language)},
        )

    async def async_step_supply(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            chosen = next(s for s in self._supplies if supply_key(s.code) == user_input[CONF_SUPPLY])
            return await self._create(chosen, multiple=True)
        configured = {entry.unique_id for entry in self._async_current_entries(include_ignore=False)}
        lang = self.hass.config.language
        options = [
            SelectOptionDict(value=supply_key(s.code), label=_label(s, lang))
            for s in self._supplies
            if supply_key(s.code) not in configured
        ]
        skipped = _skipped_text(self._skipped, lang)
        if not options:
            if skipped:
                # The others are configured: say that the missing ones exist, instead of "already configured".
                return self.async_abort(reason="supplies_not_ready", description_placeholders={"skipped": skipped})
            return self.async_abort(reason="already_configured")
        return self.async_show_form(
            step_id="supply",
            description_placeholders={"skipped": skipped},
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SUPPLY): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def _create(self, supply: Supply, multiple: bool) -> ConfigFlowResult:
        key = supply_key(supply.code)
        await self.async_set_unique_id(key)
        self._abort_if_unique_id_configured()
        title = text(self.hass.config.language, "gas_title" if supply.is_gas else "title")
        # The code only when the account has more supplies of the same commodity.
        if multiple and sum(s.is_gas == supply.is_gas for s in self._supplies) > 1:
            title = f"{title} …{supply.code[-4:]}"
        return self.async_create_entry(
            title=title,
            data={**self._credentials, CONF_SUPPLY: key, CONF_COMMODITY: _commodity(supply)},
            options={PRICE_MODE: PRICE_NONE},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            supplies, error = await self._check(entry.data[CONF_EMAIL], user_input[CONF_PASSWORD])
            if not error and not any(supply_key(s.code) == entry.data[CONF_SUPPLY] for s in supplies):
                error = "supply_missing"
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
                    )
                }
            ),
            # "skipped" for the error supplies_not_ready, when the supply of the entry is no longer usable.
            description_placeholders={
                "email": entry.data[CONF_EMAIL],
                "skipped": _skipped_text(self._skipped, self.hass.config.language),
            },
            errors=errors,
        )


class PlenitudeOptionsFlow(OptionsFlowWithReload):
    """Price of the energy: none, single, two bands (F1, F23) or three bands (F1, F2, F3). Gas: none or a single
    price per Smc."""

    def __init__(self) -> None:
        self._mode = PRICE_NONE
        # Gas: unit of the statistics (m³ or kWh), coefficient C and PCS, chosen with the kind of price and kept with
        # the prices.
        self._unit: dict[str, Any] = {}

    @property
    def _gas(self) -> bool:
        return commodity(self.config_entry) == COMMODITY_GAS

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if self._gas:
                self._unit = {GAS_UNIT: user_input.get(GAS_UNIT, GAS_UNIT_M3)}
                smc, error = parse_number(user_input.get(GAS_C) or GAS_C_DEFAULT, *GAS_C_RANGE)
                if smc is None or error:
                    errors[GAS_C] = "invalid_c"
                else:
                    self._unit[GAS_C] = smc
                if self._unit[GAS_UNIT] == GAS_UNIT_KWH:
                    pcs, error = parse_number(user_input.get(GAS_PCS) or GAS_PCS_DEFAULT, *GAS_PCS_RANGE)
                    if pcs is None or error:
                        errors[GAS_PCS] = "invalid_pcs"
                    else:
                        self._unit[GAS_PCS] = pcs
            if not errors:
                self._mode = user_input[PRICE_MODE]
                if self._mode == PRICE_NONE:
                    return self.async_create_entry(data={PRICE_MODE: PRICE_NONE, **self._unit})
                return await (self.async_step_gas_price() if self._gas else self.async_step_prices())
        modes = GAS_PRICE_MODES if self._gas else PRICE_MODES
        current = self.config_entry.options
        fields: dict[Any, Any] = {
            vol.Required(PRICE_MODE, default=current.get(PRICE_MODE, PRICE_NONE)): SelectSelector(
                SelectSelectorConfig(options=list(modes), mode=SelectSelectorMode.LIST, translation_key=PRICE_MODE)
            )
        }
        if not self._gas:
            return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))
        fields[vol.Required(GAS_UNIT, default=current.get(GAS_UNIT, GAS_UNIT_M3))] = SelectSelector(
            SelectSelectorConfig(options=list(GAS_UNITS), mode=SelectSelectorMode.LIST, translation_key=GAS_UNIT)
        )
        fields[vol.Optional(GAS_C)] = TextSelector(TextSelectorConfig(suffix="Smc/m³"))
        fields[vol.Optional(GAS_PCS)] = TextSelector(TextSelectorConfig(suffix="kWh/Smc"))
        lang = self.hass.config.language
        known = user_input or {
            GAS_C: format_number(current.get(GAS_C, GAS_C_DEFAULT), lang),
            GAS_PCS: format_number(current.get(GAS_PCS, GAS_PCS_DEFAULT), lang),
        }
        return self.async_show_form(
            step_id="gas",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), known),
            errors=errors,
        )

    async def async_step_gas(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_init(user_input)

    async def async_step_gas_price(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_prices(user_input, step_id="gas_price")

    async def async_step_prices(
        self, user_input: dict[str, Any] | None = None, step_id: str = "prices"
    ) -> ConfigFlowResult:
        fields = PRICE_FIELDS[self._mode]
        errors: dict[str, str] = {}
        if user_input is not None:
            prices: dict[str, float] = {}
            for field in fields:
                price, error = parse_number(user_input.get(field), *PRICE_RANGE)
                if price is None or error:
                    errors[field] = "invalid_price"
                else:
                    prices[field] = price
            if not errors:
                return self.async_create_entry(data={PRICE_MODE: self._mode, **prices, **self._unit})
        current = self.config_entry.options
        selector = GAS_PRICE_SELECTOR if self._gas else PRICE_SELECTOR
        schema = vol.Schema({vol.Required(field): selector for field in fields})
        lang = self.hass.config.language
        known = user_input or {f: format_number(current[f], lang) for f in fields if f in current}
        return self.async_show_form(
            step_id=step_id, data_schema=self.add_suggested_values_to_schema(schema, known), errors=errors
        )


class CostSubentryFlow(ConfigSubentryFlow):
    """An additional cost: free name and kind (monthly, two-monthly, yearly, per kW per month, per kWh, percentage),
    then the amount; the power of the contract for the costs per kW per month; whether the percentages apply.

    Home Assistant lists the costs under the entry, with buttons to add, edit and delete them. The entry is
    reloaded when they change (see ``__init__``), so that the cost history follows the costs per kWh and the
    percentages.
    """

    def __init__(self) -> None:
        self._name = ""
        self._kind = KIND_MONTHLY

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._first("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._first("reconfigure", user_input)

    @property
    def _gas(self) -> bool:
        return commodity(self._get_entry()) == COMMODITY_GAS

    def _editing(self) -> dict[str, Any]:
        """Data of the cost being edited, empty for a new one."""
        return dict(self._get_reconfigure_subentry().data) if self.source == "reconfigure" else {}

    async def _first(self, step_id: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        """Name and kind."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._name = str(user_input[COST_NAME]).strip()
            self._kind = user_input[COST_KIND]
            if self._name:
                return await self._amount(None)
            errors[COST_NAME] = "empty_name"
        editing = self._editing()
        suggested = (
            user_input or {k: editing[k] for k in (COST_NAME, COST_KIND) if k in editing} or {COST_KIND: KIND_MONTHLY}
        )
        return self.async_show_form(
            step_id=step_id, data_schema=self.add_suggested_values_to_schema(COST_SCHEMA, suggested), errors=errors
        )

    async def async_step_amount(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._amount(user_input)

    async def async_step_per_kw(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._amount(user_input)

    async def async_step_percent(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._amount(user_input)

    async def _amount(self, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        """Amount in the unit of the kind, the power for the costs per kW, the exemption from the percentages."""
        kind = self._kind
        errors: dict[str, str] = {}
        if user_input is not None:
            if kind == KIND_PERCENT:
                amount, error = parse_number(user_input.get(COST_AMOUNT), *PERCENT_RANGE)
                error = error and "invalid_percent"
            else:
                amount, error = parse_number(user_input.get(COST_AMOUNT), *AMOUNT_RANGE)
            if error:
                errors[COST_AMOUNT] = error
            power = None
            if kind == KIND_PER_KW_MONTHLY:
                power, power_error = parse_number(user_input.get(COST_POWER), *POWER_RANGE)
                if power_error:
                    errors[COST_POWER] = "invalid_power"
            if amount is not None and not errors:
                exempt = bool(user_input.get(COST_EXEMPT, False)) and kind != KIND_PERCENT
                return self._save(CostItem(name=self._name, kind=kind, amount=amount, power=power, exempt=exempt))
        return self.async_show_form(
            step_id=AMOUNT_STEPS.get(kind, "amount"),
            data_schema=self.add_suggested_values_to_schema(
                _amount_schema(kind, self._gas), user_input or self._known()
            ),
            description_placeholders={"name": self._name},
            errors=errors,
        )

    def _known(self) -> dict[str, Any]:
        """What the second step proposes: the values of the cost being edited (the amount only if its unit is the
        same), and for the costs per kW the power of the customer area when none was entered."""
        editing = self._editing()
        lang = self.hass.config.language
        known: dict[str, Any] = {}
        if editing and UNITS.get(editing[COST_KIND], "€") == UNITS.get(self._kind, "€"):
            known[COST_AMOUNT] = format_number(float(editing[COST_AMOUNT]), lang)
        if self._kind == KIND_PER_KW_MONTHLY and (power := editing.get(COST_POWER) or self._portal_power()):
            known[COST_POWER] = format_number(float(power), lang)
        if self._kind != KIND_PERCENT:
            known[COST_EXEMPT] = bool(editing.get(COST_EXEMPT, False))
        return known

    def _portal_power(self) -> float | None:
        coordinator = getattr(self._get_entry(), "runtime_data", None)
        return getattr(coordinator, "contract_power", None)

    def _save(self, item: CostItem) -> SubentryFlowResult:
        data = item.as_dict()
        if self.source == "reconfigure":
            return self.async_update_and_abort(
                self._get_entry(), self._get_reconfigure_subentry(), title=item.name, data=data
            )
        return self.async_create_entry(title=item.name, data=data)
