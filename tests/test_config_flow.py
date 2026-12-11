"""Configuration flow: login, choice of the supply, re-authentication, price options."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.plenitude.api import PlenitudeAuthError, PlenitudeSessionExpired, Supply
from custom_components.plenitude.bands import PRICE_MODE
from custom_components.plenitude.config_flow import _usable_supplies
from custom_components.plenitude.const import COMMODITY_POWER, CONF_COMMODITY, CONF_SUPPLY, DOMAIN, supply_key

from .conftest import POD, FakeClient, FakePortal

OTHER_POD = "IT001E88888888"  # fake
CREDENTIALS = {"email": "test@example.com", "password": "secret"}


def supply(pod: str) -> Supply:
    return Supply(kind="LUCE", pod=pod, pdr=None, contract_id="1", house_id="2", address="Via di prova 1")


@pytest.fixture(autouse=True)
def no_setup():
    with patch("custom_components.plenitude.async_setup_entry", return_value=True):
        yield


def login_returns(value=None, error=None, skipped=()):
    return patch(
        "custom_components.plenitude.config_flow._usable_supplies",
        AsyncMock(return_value=(value, list(skipped)), side_effect=error),
    )


@pytest.mark.parametrize(("language", "title"), [("en", "Plenitude electricity"), ("it", "Plenitude luce")])
async def test_single_supply(hass: HomeAssistant, language: str, title: str) -> None:
    hass.config.language = language  # the title follows the language of the server
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    with login_returns([supply(POD)]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title
    assert result["data"] == {**CREDENTIALS, CONF_SUPPLY: supply_key(POD), CONF_COMMODITY: COMMODITY_POWER}
    assert POD not in str(result["data"])  # only the hash of the POD is stored
    assert result["options"] == {PRICE_MODE: "none"}


async def test_two_supplies(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([supply(POD), supply(OTHER_POD)]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["step_id"] == "supply"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SUPPLY: supply_key(OTHER_POD)})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Plenitude electricity …8888"
    assert result["data"][CONF_SUPPLY] == supply_key(OTHER_POD)


@pytest.mark.parametrize(
    ("error", "value", "expected"),
    [
        (PlenitudeAuthError(403042, "Invalid LoginID"), None, "invalid_auth"),
        (PlenitudeAuthError(206002, "Account Pending Verification"), None, "invalid_auth"),
        (PlenitudeAuthError(403048, "Rate limit exceeded"), None, "too_many_requests"),
        (PlenitudeAuthError(500001, "General Server Error"), None, "cannot_connect"),
        (TimeoutError(), None, "cannot_connect"),
        (PlenitudeSessionExpired("/api/contiServices/conti/…/lista-forniture: HTTP 401"), None, "portal_refused"),
        (None, [], "no_supplies"),
    ],
)
async def test_errors(hass: HomeAssistant, error, value, expected) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns(value, error):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}


async def test_already_configured(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=supply_key(POD), data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([supply(POD)]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=supply_key(POD), data={**CREDENTIALS, CONF_SUPPLY: supply_key(POD)}
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with login_returns(error=PlenitudeAuthError(403042, "Invalid LoginID")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"password": "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    with login_returns([supply(POD)]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"password": "new"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"


async def test_price_options(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=supply_key(POD),
        data={**CREDENTIALS, CONF_SUPPLY: supply_key(POD)},
        options={PRICE_MODE: "none"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {PRICE_MODE: "three"})
    assert result["step_id"] == "prices"
    assert set(result["data_schema"].schema) == {"price_f1", "price_f2", "price_f3"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"price_f1": "0,31", "price_f2": "0.27", "price_f3": " 0,22 € "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {PRICE_MODE: "three", "price_f1": 0.31, "price_f2": 0.27, "price_f3": 0.22}

    # Back to a single price: only that price is asked and stored.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {PRICE_MODE: "single"})
    assert set(result["data_schema"].schema) == {"price"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"price": "1.234,5"})
    assert result["errors"] == {"price": "invalid_price"}  # thousands separators: refused, not guessed
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"price": "12"})
    assert result["errors"] == {"price": "invalid_price"}  # more than 10 euro per kWh
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"price": "0,29"})
    assert entry.options == {PRICE_MODE: "single", "price": 0.29}

    # The stored price is shown as a number with the decimal comma of the server language.
    hass.config.language = "it"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {PRICE_MODE: "single"})
    assert suggested(result, "price") == "0,29"


def cost_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=supply_key(POD),
        data={**CREDENTIALS, CONF_SUPPLY: supply_key(POD)},
        options={PRICE_MODE: "none"},
    )
    entry.add_to_hass(hass)
    return entry


async def add_cost(hass: HomeAssistant, entry: MockConfigEntry, name: str, kind: str) -> dict:
    """First step of a new cost (name and kind): returns the second step."""
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "cost"), context={"source": "user"})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    return await hass.config_entries.subentries.async_configure(result["flow_id"], {"name": name, "kind": kind})


async def edit_cost(hass: HomeAssistant, entry: MockConfigEntry, subentry_id: str, name: str, kind: str) -> dict:
    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    assert result["step_id"] == "reconfigure"
    return await hass.config_entries.subentries.async_configure(result["flow_id"], {"name": name, "kind": kind})


async def configure(hass: HomeAssistant, result: dict, user_input: dict) -> dict:
    return await hass.config_entries.subentries.async_configure(result["flow_id"], user_input)


def suffix(result: dict, field: str) -> str | None:
    for key, selector in result["data_schema"].schema.items():
        if key == field:
            return selector.config.get("suffix")
    raise KeyError(field)


async def test_costs(hass: HomeAssistant) -> None:
    """Costs are subentries: as many as wanted, name and kind first, then the amount (at most 6 decimals) in the
    unit of the kind and whether the percentages apply."""
    entry = cost_entry(hass)

    result = await add_cost(hass, entry, "Canone RAI", "yearly")
    assert result["step_id"] == "amount" and suffix(result, "amount") == "€"
    assert result["description_placeholders"] == {"name": "Canone RAI"}
    result = await configure(hass, result, {"amount": "90", "exempt": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    result = await add_cost(hass, entry, " Oneri di sistema ", "per_kwh")
    assert result["step_id"] == "amount" and suffix(result, "amount") == "€/kWh"
    result = await configure(hass, result, {"amount": "0,041234"})  # exempt left out: not exempt
    assert result["type"] is FlowResultType.CREATE_ENTRY
    costs = {sub.title: dict(sub.data) for sub in entry.subentries.values()}
    assert costs == {
        "Canone RAI": {"name": "Canone RAI", "kind": "yearly", "amount": 90.0, "exempt": True},
        "Oneri di sistema": {"name": "Oneri di sistema", "kind": "per_kwh", "amount": 0.041234, "exempt": False},
    }

    result = await add_cost(hass, entry, "Troppi decimali", "monthly")
    result = await configure(hass, result, {"amount": "0,1234567"})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"amount": "too_many_decimals"}
    for typed in ("9,15,3", "1.234,56", "nove", ""):
        result = await configure(hass, result, {"amount": typed})
        assert result["errors"] == {"amount": "invalid_number"}, typed
    result = await configure(hass, result, {"amount": "100000,01"})
    assert result["errors"] == {"amount": "out_of_range"}
    result = await hass.config_entries.subentries.async_init((entry.entry_id, "cost"), context={"source": "user"})
    result = await configure(hass, result, {"name": "   ", "kind": "monthly"})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"name": "empty_name"}

    # Edit one: both steps start from its values.
    subentry_id = next(sid for sid, sub in entry.subentries.items() if sub.title == "Canone RAI")
    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    assert suggested(result, "name") == "Canone RAI" and suggested(result, "kind") == "yearly"
    result = await configure(hass, result, {"name": "Canone TV", "kind": "monthly"})
    assert suggested(result, "amount") == "90" and suggested(result, "exempt") is True
    result = await configure(hass, result, {"amount": "9", "exempt": True})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.subentries[subentry_id].title == "Canone TV"
    expected = {"name": "Canone TV", "kind": "monthly", "amount": 9.0, "exempt": True}
    assert dict(entry.subentries[subentry_id].data) == expected


async def test_cost_percent(hass: HomeAssistant) -> None:
    """A percentage (VAT): amount in %, between -100 and 100, never exempt; switching to euro drops the amount."""
    entry = cost_entry(hass)
    result = await add_cost(hass, entry, "IVA", "percent")
    assert result["step_id"] == "percent" and suffix(result, "amount") == "%"
    assert "exempt" not in result["data_schema"].schema  # the percentages do not apply to each other
    for typed in ("100,5", "-101", "dieci", "10.1234567"):
        result = await configure(hass, result, {"amount": typed})
        assert result["errors"] == {"amount": "invalid_percent"}, typed
    result = await configure(hass, result, {"amount": "10"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry_id,) = entry.subentries
    assert dict(entry.subentries[subentry_id].data) == {"name": "IVA", "kind": "percent", "amount": 10.0}

    # Same unit: the amount is suggested again (with the decimal comma when the server is in Italian).
    hass.config.language = "it"
    result = await edit_cost(hass, entry, subentry_id, "IVA ridotta", "percent")
    assert suggested(result, "amount") == "10"
    result = await configure(hass, result, {"amount": "4,5"})
    assert dict(entry.subentries[subentry_id].data) == {"name": "IVA ridotta", "kind": "percent", "amount": 4.5}
    result = await edit_cost(hass, entry, subentry_id, "IVA ridotta", "percent")
    assert suggested(result, "amount") == "4,5"
    # Another unit: 4.5 % is not 4.5 euro, nothing is suggested.
    result = await edit_cost(hass, entry, subentry_id, "Quota fissa", "monthly")
    assert suggested(result, "amount") is None and suggested(result, "exempt") is False


def suggested(result: dict, field: str):
    for key in result["data_schema"].schema:
        if key == field:
            return (key.description or {}).get("suggested_value")
    raise KeyError(field)


async def test_cost_per_kw_asks_the_power(hass: HomeAssistant) -> None:
    """A cost per kW per month asks the power of the contract with the amount, and keeps it when edited."""
    entry = cost_entry(hass)
    result = await add_cost(hass, entry, "Quota potenza", "per_kw_monthly")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "per_kw"
    assert suffix(result, "amount") == "€/kW" and suffix(result, "power") == "kW"
    assert result["description_placeholders"] == {"name": "Quota potenza"}
    assert suggested(result, "power") is None  # entry not loaded: no power from the customer area
    result = await configure(hass, result, {"amount": "1,716", "power": "0"})
    assert result["errors"] == {"power": "invalid_power"}
    result = await configure(hass, result, {"amount": "1,716", "power": "4,5"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry_id,) = entry.subentries
    expected = {"name": "Quota potenza", "kind": "per_kw_monthly", "amount": 1.716, "power": 4.5, "exempt": False}
    assert dict(entry.subentries[subentry_id].data) == expected

    # Edit: the amount and the power entered before are suggested.
    result = await edit_cost(hass, entry, subentry_id, "Quota potenza", "per_kw_monthly")
    assert result["step_id"] == "per_kw" and suggested(result, "power") == "4.5"
    assert suggested(result, "amount") == "1.716"
    result = await configure(hass, result, {"amount": "1.8", "power": "6"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert dict(entry.subentries[subentry_id].data) == {**expected, "amount": 1.8, "power": 6.0}

    # Changed to a monthly cost: no power.
    result = await edit_cost(hass, entry, subentry_id, "Quota fissa", "monthly")
    assert result["step_id"] == "amount" and "power" not in result["data_schema"].schema
    result = await configure(hass, result, {"amount": "9"})
    assert result["type"] is FlowResultType.ABORT
    expected = {"name": "Quota fissa", "kind": "monthly", "amount": 9.0, "exempt": False}
    assert dict(entry.subentries[subentry_id].data) == expected


@pytest.mark.parametrize("refused", [False, True])
async def test_the_throw_away_login_is_closed(hass: HomeAssistant, refused: bool) -> None:
    """The login of the configuration is closed, also when the portal refuses the data."""
    portal = FakePortal()
    client = FakeClient(portal)
    if refused:
        client.get_supplies = AsyncMock(side_effect=PlenitudeSessionExpired("HTTP 401"))
    with patch("custom_components.plenitude.config_flow.PlenitudeClient", return_value=client):
        if refused:
            with pytest.raises(PlenitudeSessionExpired):
                await _usable_supplies(hass, "test@example.com", "secret")
        else:
            assert len((await _usable_supplies(hass, "test@example.com", "secret"))[0]) == 1
    assert (portal.logins, portal.logouts) == (1, 1)


async def test_no_usable_supply_is_described_without_codes(hass: HomeAssistant) -> None:
    """Without a usable supply the log says what the account has (kind, status, analysis), not its codes."""
    portal = FakePortal()
    client = FakeClient(portal)
    client.get_supplies = AsyncMock(
        return_value=[
            Supply(kind="GAS", pod=None, pdr="99999999999999", analysis=False, status="ATTIVO", user_type="RETAIL")
        ]
    )
    # A handler of its own, not caplog: the CI runs pytest with -p no:logging.
    messages: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: messages.append(record.getMessage())
    logger = logging.getLogger("custom_components.plenitude.config_flow")
    logger.addHandler(handler)
    try:
        with patch("custom_components.plenitude.config_flow.PlenitudeClient", return_value=client):
            usable, skipped = await _usable_supplies(hass, "test@example.com", "secret")
            assert usable == [] and len(skipped) == 1
    finally:
        logger.removeHandler(handler)
    assert any("supplies of the account: GAS (ATTIVO, RETAIL, analysis no)" in m for m in messages)
    assert any("electricity: Energy Tracker in the Plenitude app, 2G meter only" in m for m in messages)
    assert not any("99999999999999" in m for m in messages)


# Supplies skipped because they have no consumption analysis (issue #6).
PDR = "99999999999999"  # fake
NEW_GAS = Supply(kind="GAS", pod=None, pdr=PDR, analysis=True, address="Via di prova 1")
NO_ANALYSIS_GAS = Supply(kind="GAS", pod=None, pdr=PDR, analysis=False, address="Via di prova 1")
NO_ANALYSIS_POWER = Supply(kind="LUCE", pod=POD, pdr=None, analysis=False, address="Via di prova 2")


async def test_single_supply_with_a_skipped_one_shows_why(hass: HomeAssistant) -> None:
    """First "Add integration": the choice is shown also for one supply, with the reason of the missing one."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([supply(POD)], skipped=[NEW_GAS]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "supply"
    skipped = result["description_placeholders"]["skipped"]
    assert "Plenitude gas: Via di prova 1 (PDR …9999)" in skipped
    assert "the customer area does not give its consumption yet" in skipped
    assert PDR not in skipped
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SUPPLY: supply_key(POD)})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_others_configured_and_skipped(hass: HomeAssistant) -> None:
    """Second "Add integration": not "already configured", but why the gas supply is not offered."""
    MockConfigEntry(domain=DOMAIN, unique_id=supply_key(POD), data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([supply(POD)], skipped=[NEW_GAS]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "supplies_not_ready"
    assert "PDR …9999" in result["description_placeholders"]["skipped"]


async def test_only_skipped_supplies(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([], skipped=[NO_ANALYSIS_POWER, NO_ANALYSIS_GAS]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "supplies_not_ready"}
    # Electricity says how to get the analysis (Energy Tracker, 2G meter only); gas does not, it is not for gas.
    power, gas = result["description_placeholders"]["skipped"].splitlines()[-2:]
    assert "no consumption analysis: turn on Energy Tracker in the Plenitude app (electricity with a 2G meter" in power
    assert gas.endswith(": no consumption analysis in the customer area")


async def test_reasons_in_italian(hass: HomeAssistant) -> None:
    hass.config.language = "it"
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([], skipped=[NEW_GAS, NO_ANALYSIS_POWER, NO_ANALYSIS_GAS]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
    new_gas, power, gas = result["description_placeholders"]["skipped"].splitlines()[-3:]
    assert new_gas.endswith(": l'area clienti non ne fornisce ancora i consumi")
    assert "senza analisi dei consumi: attiva Energy Tracker nell'app Plenitude (solo luce con contatore 2G)" in power
    assert gas.endswith(": senza analisi dei consumi nell'area clienti")


async def test_reauth_when_the_supply_is_skipped(hass: HomeAssistant) -> None:
    """Re-authentication when the supply of the entry is no longer usable: the error lists it with the reason."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=supply_key(PDR), data={**CREDENTIALS, CONF_SUPPLY: supply_key(PDR)}
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with login_returns([], skipped=[NEW_GAS]):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"password": "new"})
    assert result["errors"] == {"base": "supplies_not_ready"}
    assert "PDR …9999" in result["description_placeholders"]["skipped"]
    assert entry.data["password"] == "secret"


TRANSLATIONS = Path(__file__).parents[1] / "custom_components" / "plenitude" / "translations"


def missing_placeholders(result, language: str) -> set[str]:
    """Placeholders of the texts shown for a result that the flow does not pass: the frontend of Home Assistant
    shows "Translation error" instead of such a text."""
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))["config"]
    if result["type"] is FlowResultType.ABORT:
        shown = [texts["abort"][result["reason"]]]
    else:
        step = texts["step"][result["step_id"]]
        shown = [step.get("description", "")] + [texts["error"][e] for e in (result["errors"] or {}).values()]
    needed = {name for t in shown for name in re.findall(r"{(\w+)}", t)}
    return needed - set(result.get("description_placeholders") or {})


@pytest.mark.parametrize("language", ["en", "it"])
async def test_every_text_has_its_placeholders(hass: HomeAssistant, language: str) -> None:
    """Every form, error and abort of the flow, with and without skipped supplies, gets the placeholders of its
    text."""
    hass.config.language = language
    results = []
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    results.append(result)
    for usable, skipped in (([], [NEW_GAS]), ([], []), ([supply(POD)], [NO_ANALYSIS_GAS])):
        with login_returns(usable, skipped=skipped):
            result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
        results.append(result)  # errors supplies_not_ready and no_supplies, then the choice of the supply
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=supply_key(POD), data={**CREDENTIALS, CONF_SUPPLY: supply_key(POD)}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    with login_returns([supply(POD)], skipped=[NEW_GAS]):
        results.append(await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS))  # abort
    result = await entry.start_reauth_flow(hass)
    results.append(result)
    for usable, skipped in (([], [NEW_GAS]), ([supply(OTHER_POD)], [])):
        with login_returns(usable, skipped=skipped):
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {"password": "new"})
        results.append(result)  # errors supplies_not_ready and supply_missing
    assert [r.get("errors") or r.get("reason") or r["step_id"] for r in results] == [
        "user",
        {"base": "supplies_not_ready"},
        {"base": "no_supplies"},
        "supply",
        "supplies_not_ready",
        "reauth_confirm",
        {"base": "supplies_not_ready"},
        {"base": "supply_missing"},
    ]
    for r in results:
        assert not missing_placeholders(r, language), r
