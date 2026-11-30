"""The ``plenitude_new_data`` event: newer data announced once, not the first import, not again after a restart."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.plenitude.api import ROME
from custom_components.plenitude.bands import PRICE_MODE
from custom_components.plenitude.const import COMMODITY_GAS, COMMODITY_POWER, EVENT_NEW_DATA

from .conftest import KWH_PER_HOUR, FakePortal
from .test_gas import GasPortal, gas_portal, setup_gas  # noqa: F401 (fixture)
from .test_sync import days, setup


async def test_electricity_new_day(recorder_mock, hass: HomeAssistant, freezer, fake_client: FakePortal) -> None:
    events = async_capture_events(hass, EVENT_NEW_DATA)
    freezer.move_to(datetime(2026, 11, 22, 12, tzinfo=ROME))
    fake_client.days = days(date(2026, 11, 1), date(2026, 11, 20))
    entry = await setup(hass, {PRICE_MODE: "single", "price": 0.2})
    assert events == []  # the first import is not news

    fake_client.days.add(date(2026, 11, 21))
    freezer.move_to(datetime(2026, 11, 23, 12, tzinfo=ROME))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    data = events[0].data
    assert data["entry_id"] == entry.entry_id and data["commodity"] == COMMODITY_POWER
    assert data["last_day"] == "2026-11-21" and data["unit"] == "kWh"
    assert data["consumption"] == pytest.approx(24 * KWH_PER_HOUR)
    assert data["cost"] == pytest.approx(24 * KWH_PER_HOUR * 0.2, abs=0.01)

    # Nothing new, and a restart: no event again.
    await entry.runtime_data.async_refresh()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(events) == 1


async def test_gas_new_month(
    recorder_mock,
    hass: HomeAssistant,
    freezer,
    gas_portal: GasPortal,  # noqa: F811 (the fixture of test_gas)
) -> None:
    events = async_capture_events(hass, EVENT_NEW_DATA)
    freezer.move_to(datetime(2026, 11, 26, 12, tzinfo=ROME))
    gas_portal.months = {(2026, 10): 31.0}
    entry = await setup_gas(hass, {PRICE_MODE: "single", "price": 1.2})
    assert events == []

    gas_portal.months[(2026, 11)] = 30.0
    freezer.move_to(datetime(2026, 12, 3, 12, tzinfo=ROME))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    data = events[0].data
    assert data["commodity"] == COMMODITY_GAS and data["last_month"] == "2026-11"
    assert data["consumption"] == pytest.approx(30.0) and data["unit"] == "m³"
    assert data["cost"] == pytest.approx(36.0)
