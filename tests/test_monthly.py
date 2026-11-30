"""Supplies without the consumption analysis: the monthly readings of ``consumptionData`` (issue #4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.plenitude.api import ROME, MonthlyReading, PlenitudeClient, Supply, monthly_readings
from custom_components.plenitude.bands import PRICE_MODE
from custom_components.plenitude.config_flow import _usable_supplies
from custom_components.plenitude.const import (
    COMMODITY_GAS,
    COMMODITY_POWER,
    CONF_COMMODITY,
    CONF_SOURCE,
    CONF_SUPPLY,
    DOMAIN,
    SOURCE_MONTHLY,
    statistic_prefix,
    supply_key,
)
from custom_components.plenitude.monthly import reading_periods, spread
from custom_components.plenitude.websocket import ws_info

from .conftest import POD, FakeClient, FakePortal

PDR = "99999999999999"  # fake
CREDENTIALS = {"email": "test@example.com", "password": "secret"}
POWER = statistic_prefix(supply_key(POD), COMMODITY_POWER)
GAS = statistic_prefix(supply_key(PDR), COMMODITY_GAS)


def power_supply(pdf: str | None = "P1") -> Supply:
    return Supply(kind="POWER", pod=POD, pdr=None, analysis=False, pdf=pdf, address="Via di prova 1")


def gas_supply(pdf: str | None = "G1") -> Supply:
    return Supply(kind="GAS", pod=None, pdr=PDR, analysis=False, pdf=pdf, address="Via di prova 1")


def power_item(month0: int, reading: str, f1: int, f2: int, f3: int, partial: bool = False) -> dict:
    # Shape of the capture of 2026-11-30 (values made up).
    return {
        "month": "Ott",
        "numericalMonth": month0,
        "year": "2026",
        "lastYear": "2025",
        "lastYearConsumptions": None,
        "lastYearPercentDiff": None,
        "isPartial": partial,
        "lastReadingDate": reading,
        "consumptionsF1": f1,
        "consumptionsF2": f2,
        "consumptionsF3": f3,
        "consumptionsF2F3": f2 + f3,
    }


def gas_item(month0: int, reading: str, smc: float) -> dict:
    return {"month": "Ott", "numericalMonth": month0, "year": "2026", "isPartial": False,
            "lastReadingDate": reading, "consumptions": smc}  # fmt: skip


ENTRIES = [
    {"pdf": "P1", "type": "LUCE", "showChart": True, "consumptions": [power_item(9, "31/10/2026", 120, 90, 110)]},
    {"pdf": "G1", "type": "GAS", "showChart": True, "consumptions": [gas_item(9, "31/10/2026", 25)]},
]


# ------------------------------------------------------------------ parsing


def test_readings_of_each_supply() -> None:
    power = monthly_readings(ENTRIES, power_supply())
    assert power == [
        MonthlyReading(month=(2026, 10), end=date(2026, 10, 31), total=320.0, bands={"f1": 120, "f2": 90, "f3": 110})
    ]
    assert monthly_readings(ENTRIES, gas_supply()) == [
        MonthlyReading(month=(2026, 10), end=date(2026, 10, 31), total=25.0, bands={})
    ]


def test_readings_by_type_without_pdf_and_not_of_another_supply() -> None:
    # Without the codicePdf: the only entry of the type.
    assert len(monthly_readings(ENTRIES, power_supply(pdf=None))) == 1
    # Another supply of the same type (different pdf): nothing.
    assert monthly_readings(ENTRIES, power_supply(pdf="P2")) == []
    two = [*ENTRIES, {**ENTRIES[0], "pdf": "P2"}]
    assert monthly_readings(two, power_supply(pdf=None)) == []  # ambiguous


def test_partial_and_broken_readings_are_skipped() -> None:
    entries = [
        {
            "pdf": "P1",
            "type": "LUCE",
            "consumptions": [
                power_item(9, "31/10/2026", 1, 1, 1),
                power_item(10, "20/11/2026", 1, 1, 1, partial=True),
                power_item(10, "not a date", 1, 1, 1),
                {**power_item(8, "30/09/2026", 1, 1, 1), "numericalMonth": None},
            ],
        }
    ]
    assert [r.end for r in monthly_readings(entries, power_supply())] == [date(2026, 10, 31)]


async def test_client_reads_consumption_data() -> None:
    client = PlenitudeClient(SimpleNamespace())
    client._service = AsyncMock(return_value={"supplies": ENTRIES})
    readings = await client.get_monthly_readings(SimpleNamespace(account_code="A"), gas_supply())
    assert [r.total for r in readings] == [25.0]
    client._service.assert_awaited_once_with("GET", "/api/consumptionData", params={"codiceContoCliente": "A"})


async def test_only_the_supplies_without_the_analysis_are_monthly(hass: HomeAssistant) -> None:
    """A new supply with the analysis but not in the energy profile yet is not offered as monthly (issue #6)."""
    client = FakeClient(FakePortal())
    pending = Supply(kind="GAS", pod=None, pdr=PDR, analysis=True)
    client.get_supplies = AsyncMock(return_value=[power_supply(), pending])
    with patch("custom_components.plenitude.config_flow.PlenitudeClient", return_value=client):
        usable = await _usable_supplies(hass, "test@example.com", "secret")
    assert [s.kind for s in usable] == ["POWER"]


def test_list_of_supplies_keeps_the_pdf_code() -> None:
    supply = power_supply()
    assert supply.monthly_only
    assert not Supply(kind="POWER", pod=POD, pdr=None, contract_id="1", house_id="2").monthly_only


# ------------------------------------------------------------------ periods


def reading(end: date, total: float, **bands: float) -> MonthlyReading:
    return MonthlyReading(month=(end.year, end.month), end=end, total=total, bands=bands)


def test_periods_follow_the_reading_dates() -> None:
    periods = reading_periods(
        [reading(date(2026, 11, 15), 1), reading(date(2026, 10, 31), 1), reading(date(2027, 3, 31), 1)]
    )
    assert [(start, end) for start, end, _ in periods] == [
        (date(2026, 10, 1), date(2026, 10, 31)),  # the first: one month back
        (date(2026, 11, 1), date(2026, 11, 15)),  # from the day after the previous reading
        (date(2027, 3, 1), date(2027, 3, 31)),  # too far from the previous: one month back, no made-up months
    ]
    assert reading_periods([reading(date(2026, 3, 30), 1)])[0][0] == date(2026, 3, 1)  # 28 February + 1
    assert reading_periods([reading(date(2026, 11, 15), 1)])[0][0] == date(2026, 10, 16)


def test_spread_keeps_the_totals_and_skips_the_future() -> None:
    readings = [reading(date(2026, 10, 31), 31.0, f1=15.5, f2=15.5), reading(date(2026, 12, 31), 31.0)]
    series = spread(readings, today=date(2026, 12, 1))
    assert len(series["total"]) == 31 and sum(series["total"].values()) == pytest.approx(31.0)
    assert sum(series["f1"].values()) == pytest.approx(15.5)
    assert max(series["total"]) == date(2026, 10, 31)


# ------------------------------------------------------------------ integration


@dataclass
class MonthlyPortal(FakePortal):
    entries: list[dict] = field(default_factory=list)
    supplies: list[Supply] = field(default_factory=list)


class FakeMonthlyClient(FakeClient):
    portal: MonthlyPortal

    async def get_supplies(self, account) -> list[Supply]:
        return list(self.portal.supplies)

    async def get_day(self, account, supply, day):
        raise AssertionError("no consumption analysis for these supplies")

    async def get_monthly_readings(self, account, supply) -> list[MonthlyReading]:
        return monthly_readings(self.portal.entries, supply)


@pytest.fixture
def monthly_portal():
    portal = MonthlyPortal(supplies=[power_supply(), gas_supply()], entries=[dict(e) for e in ENTRIES])
    with (
        patch("custom_components.plenitude.coordinator.PlenitudeClient", lambda session: FakeMonthlyClient(portal)),
        patch("custom_components.plenitude.coordinator.REQUEST_PAUSE", 0),
    ):
        yield portal


async def rows(hass: HomeAssistant, statistic_id: str) -> list[dict]:
    await async_wait_recording_done(hass)
    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return stats.get(statistic_id, [])


async def setup_entry(hass: HomeAssistant, code: str, commodity: str, options: dict) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Plenitude",
        unique_id=supply_key(code),
        data={
            **CREDENTIALS,
            CONF_SUPPLY: supply_key(code),
            CONF_COMMODITY: commodity,
            CONF_SOURCE: SOURCE_MONTHLY,
        },
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return entry


def sensor(hass: HomeAssistant, code: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{supply_key(code)}_{key}")
    return hass.states.get(entity_id) if entity_id else None


async def test_power_from_monthly_readings(
    recorder_mock, hass: HomeAssistant, freezer, monthly_portal: MonthlyPortal
) -> None:
    freezer.move_to(datetime(2026, 11, 30, 12, tzinfo=ROME))
    options = {PRICE_MODE: "three", "price_f1": 0.2, "price_f2": 0.1, "price_f3": 0.05}
    entry = await setup_entry(hass, POD, COMMODITY_POWER, options)

    energy = await rows(hass, f"{POWER}_consumo")
    assert len(energy) == 31  # October, one row per day at local midnight
    assert energy[0]["start"] == datetime(2026, 10, 1, tzinfo=ROME).timestamp()
    assert energy[-1]["sum"] == pytest.approx(320.0)
    assert (await rows(hass, f"{POWER}_f1"))[-1]["sum"] == pytest.approx(120.0)
    assert (await rows(hass, f"{POWER}_f3"))[-1]["sum"] == pytest.approx(110.0)
    assert (await rows(hass, f"{POWER}_costo"))[-1]["sum"] == pytest.approx(120 * 0.2 + 90 * 0.1 + 110 * 0.05)
    metadata = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={f"{POWER}_consumo"})
    )
    assert metadata[f"{POWER}_consumo"][1]["unit_of_measurement"] == "kWh"
    assert sensor(hass, POD, "ultimo_giorno").state == "2026-10-31"
    assert float(sensor(hass, POD, "consumo_ultimo_giorno").state) == pytest.approx(320 / 31, abs=1e-3)

    # The cards need hours: they do not see this entry.
    connection = MagicMock()
    ws_info(hass, connection, {"id": 1, "type": f"{DOMAIN}/info"})
    connection.send_result.assert_called_once_with(1, {"entries": []})

    # November is read; October is no longer listed: it stays, the sums continue.
    monthly_portal.entries[0]["consumptions"] = [power_item(10, "30/11/2026", 100, 50, 50)]
    freezer.move_to(datetime(2026, 12, 2, 12, tzinfo=ROME))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    energy = await rows(hass, f"{POWER}_consumo")
    assert len(energy) == 61 and energy[-1]["sum"] == pytest.approx(520.0)
    total = 0.0
    for row in energy:
        total += row["state"]
        assert row["sum"] == pytest.approx(total, abs=1e-6)


async def test_gas_from_monthly_readings(
    recorder_mock, hass: HomeAssistant, freezer, monthly_portal: MonthlyPortal
) -> None:
    freezer.move_to(datetime(2026, 11, 30, 12, tzinfo=ROME))
    await setup_entry(hass, PDR, COMMODITY_GAS, {PRICE_MODE: "single", "price": 1.5})
    volume = await rows(hass, f"{GAS}_consumo")
    assert len(volume) == 31 and volume[-1]["sum"] == pytest.approx(25.0, abs=1e-4)  # rounded daily shares
    assert (await rows(hass, f"{GAS}_costo"))[-1]["sum"] == pytest.approx(37.5, abs=1e-4)
    assert sensor(hass, PDR, "ultimo_mese").state == "2026-10-01"
    assert float(sensor(hass, PDR, "consumo_ultimo_mese").state) == pytest.approx(25.0)


async def test_no_readings_yet(recorder_mock, hass: HomeAssistant, freezer, monthly_portal: MonthlyPortal) -> None:
    freezer.move_to(datetime(2026, 11, 30, 12, tzinfo=ROME))
    monthly_portal.entries = []
    await setup_entry(hass, POD, COMMODITY_POWER, {PRICE_MODE: "none"})
    assert await rows(hass, f"{POWER}_consumo") == []


async def test_config_flow_offers_the_supplies_without_analysis(hass: HomeAssistant) -> None:
    with (
        patch(
            "custom_components.plenitude.config_flow._usable_supplies",
            AsyncMock(return_value=[power_supply(), gas_supply()]),
        ),
        patch("custom_components.plenitude.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)
        labels = [o["label"] for o in result["data_schema"].schema[CONF_SUPPLY].config["options"]]
        assert all("monthly readings only" in label for label in labels)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SUPPLY: supply_key(PDR)})
    assert result["data"][CONF_SOURCE] == SOURCE_MONTHLY
    assert result["data"][CONF_COMMODITY] == COMMODITY_GAS
