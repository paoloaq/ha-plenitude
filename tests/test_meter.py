"""Readings of the gas meter and window of the self-reading (``storico-letture``)."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.plenitude.api import (
    ROME,
    MeterReading,
    MeterReadings,
    PlenitudeClient,
    PlenitudeError,
    meter_readings,
)
from custom_components.plenitude.bands import PRICE_MODE
from custom_components.plenitude.const import DOMAIN, supply_key

from .test_gas import PDR, GasPortal, gas_portal, setup_gas  # noqa: F401 (fixture)

# Shape of the capture of 2026-11-30 (values made up): the same reading listed twice, by two systems.
ANSWER = {
    "codiceEsito": "OK",
    "codiceMisuratore": "M1",
    "commodity": "DUAL",
    "dataAutoletturaA": None,
    "dataAutoletturaDa": None,
    "elencoLetture": [
        {"dataLettura": "30/09/2026", "numPagina": "1", "segnanteFinaleMisuratore": "1200", "statoAGL": "VALID",
         "tipoLettura": "Distributore"},
        {"dataLettura": "31/10/2026", "numPagina": "1", "segnanteFinaleMisuratore": "1234", "statoAGL": None,
         "tipoLettura": "LETTURA DISTRIBUTORE"},
        {"dataLettura": "31/10/2026", "numPagina": "1", "segnanteFinaleMisuratore": "1234", "statoAGL": "VALID",
         "tipoLettura": "Distributore"},
    ],
    "statoConto": "ATTIVO",
    "ultimaLettura": {"dataLettura": "31/10/2026", "numPagina": None, "segnanteFinaleMisuratore": "1234",
                      "statoAGL": "VALID", "tipoLettura": "Distributore"},
}  # fmt: skip


def test_readings_and_window() -> None:
    readings = meter_readings(ANSWER)
    assert readings.meter == "M1" and readings.window_from is None and readings.window_to is None
    assert [(r.day, r.value) for r in readings.readings] == [(date(2026, 9, 30), 1200), (date(2026, 10, 31), 1234)]
    assert readings.last == MeterReading(day=date(2026, 10, 31), value=1234, kind="Distributore", valid=True)
    window = meter_readings({**ANSWER, "dataAutoletturaDa": "25/11/2026", "dataAutoletturaA": "2026-12-02"})
    assert (window.window_from, window.window_to) == (date(2026, 11, 25), date(2026, 12, 2))
    assert meter_readings(None).last is None
    assert meter_readings({"elencoLetture": [{"dataLettura": "x", "segnanteFinaleMisuratore": "1"}]}).readings == []


async def test_client_asks_storico_letture() -> None:
    client = PlenitudeClient(SimpleNamespace())
    client._service = AsyncMock(return_value=ANSWER)
    readings = await client.get_meter_readings(SimpleNamespace(account_code="A"))
    assert readings.last.value == 1234
    client._service.assert_awaited_once_with("GET", "/api/autoletture/A/storico-letture", params={"provenienza": ""})


def state(hass: HomeAssistant, platform: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{supply_key(PDR)}_{key}")
    return hass.states.get(entity_id) if entity_id else None


async def test_meter_sensors(recorder_mock, hass: HomeAssistant, freezer, gas_portal: GasPortal) -> None:  # noqa: F811
    freezer.move_to(datetime(2026, 11, 26, 12, tzinfo=ROME))
    gas_portal.months = {(2026, 10): 31.0}
    gas_portal.meter = meter_readings(
        {**ANSWER, "codiceMisuratore": None, "dataAutoletturaDa": "25/11/2026", "dataAutoletturaA": "02/12/2026"}
    )
    entry = await setup_gas(hass, {PRICE_MODE: "none"})
    reading = state(hass, "sensor", "lettura_contatore")
    assert reading.state == "1234" and reading.attributes["unit_of_measurement"] == "m³"
    assert reading.attributes["day"] == "2026-10-31" and reading.attributes["kind"] == "Distributore"
    assert state(hass, "sensor", "data_lettura_contatore").state == "2026-10-31"
    open_ = state(hass, "binary_sensor", "autolettura_aperta")
    assert open_.state == "on" and open_.attributes["from"] == "2026-11-25" and open_.attributes["to"] == "2026-12-02"

    # The window is over; then the readings cannot be read: the last ones known stay, the sync does not fail.
    gas_portal.meter = meter_readings({**ANSWER, "codiceMisuratore": None})
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "autolettura_aperta").state == "off"
    entry.runtime_data.client.get_meter_readings = AsyncMock(side_effect=PlenitudeError("down"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert state(hass, "sensor", "lettura_contatore").state == "1234"


async def test_readings_of_another_meter_are_not_used(
    recorder_mock,
    hass: HomeAssistant,
    freezer,
    gas_portal: GasPortal,  # noqa: F811
) -> None:
    freezer.move_to(datetime(2026, 11, 26, 12, tzinfo=ROME))
    gas_portal.months = {(2026, 10): 31.0}
    gas_portal.meter = MeterReadings(
        meter="OTHER", window_from=None, window_to=None,
        readings=[MeterReading(day=date(2026, 10, 31), value=99, kind=None, valid=True)],
    )  # fmt: skip
    gas_portal.supply_meter = "MINE"
    await setup_gas(hass, {PRICE_MODE: "none"})
    assert state(hass, "sensor", "lettura_contatore").state == "unknown"


@pytest.mark.parametrize("value", ["1234", " 1234 "])
def test_index_as_text(value: str) -> None:
    answer = {"elencoLetture": [{"dataLettura": "31/10/2026", "segnanteFinaleMisuratore": value}]}
    assert meter_readings(answer).last.value == 1234
