"""Sensors: the last day with data, its consumption and its cost (energy, costs per kWh and percentages on them, no
periodic costs). Gas: the last month with a reading, its volume and its cost; the last reading of the meter (its
index, as on the meter) and its day.

They have no ``state_class`` on purpose: the history is in the imported statistics, and a sensor with a
state class would produce a second, misplaced copy (the values refer to two days ago).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import COMMODITY_GAS, CONF_SUPPLY, DOMAIN
from .coordinator import CURRENCY, PlenitudeConfigEntry, PlenitudeCoordinator, PlenitudeData
from .texts import text


@dataclass(frozen=True, kw_only=True)
class PlenitudeSensorDescription(SensorEntityDescription):
    value: Callable[[PlenitudeData], float | date | None]
    needs_cost: bool = False
    attributes: Callable[[PlenitudeData], dict] | None = None


SENSORS = (
    PlenitudeSensorDescription(
        key="ultimo_giorno",
        translation_key="ultimo_giorno",
        device_class=SensorDeviceClass.DATE,
        value=lambda data: data.last_day,
    ),
    PlenitudeSensorDescription(
        key="consumo_ultimo_giorno",
        translation_key="consumo_ultimo_giorno",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=lambda data: data.last_day_kwh,
    ),
    PlenitudeSensorDescription(
        key="costo_ultimo_giorno",
        translation_key="costo_ultimo_giorno",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value=lambda data: data.last_day_cost,
        needs_cost=True,
    ),
)


GAS_SENSORS = (
    PlenitudeSensorDescription(
        key="ultimo_mese",
        translation_key="ultimo_mese",
        device_class=SensorDeviceClass.DATE,
        value=lambda data: data.last_month,
    ),
    PlenitudeSensorDescription(
        key="consumo_ultimo_mese",
        translation_key="consumo_ultimo_mese",
        device_class=SensorDeviceClass.GAS,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=1,
        value=lambda data: data.last_month_volume,
    ),
    PlenitudeSensorDescription(
        key="lettura_contatore",
        translation_key="lettura_contatore",
        device_class=SensorDeviceClass.GAS,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        suggested_display_precision=0,
        value=lambda data: data.meter_reading,
        attributes=lambda data: {
            "day": data.meter_reading_day.isoformat() if data.meter_reading_day else None,
            "kind": data.meter_reading_kind,
        },
    ),
    PlenitudeSensorDescription(
        key="data_lettura_contatore",
        translation_key="data_lettura_contatore",
        device_class=SensorDeviceClass.DATE,
        value=lambda data: data.meter_reading_day,
    ),
    PlenitudeSensorDescription(
        key="costo_ultimo_mese",
        translation_key="costo_ultimo_mese",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value=lambda data: data.last_month_cost,
        needs_cost=True,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: PlenitudeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        PlenitudeSensor(coordinator, description)
        for description in (GAS_SENSORS if coordinator.commodity == COMMODITY_GAS else SENSORS)
        if coordinator.has_cost or not description.needs_cost
    )


class PlenitudeSensor(CoordinatorEntity[PlenitudeCoordinator], SensorEntity):
    _attr_has_entity_name = True
    entity_description: PlenitudeSensorDescription

    def __init__(self, coordinator: PlenitudeCoordinator, description: PlenitudeSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        key = coordinator.config_entry.data[CONF_SUPPLY]
        self._attr_unique_id = f"{key}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)},
            name=coordinator.config_entry.title,
            manufacturer="Eni Plenitude",
            model=text(coordinator.language, "gas_model" if coordinator.commodity == COMMODITY_GAS else "model"),
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> float | date | None:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict | None:
        if self.coordinator.data is None or self.entity_description.attributes is None:
            return None
        return self.entity_description.attributes(self.coordinator.data)
