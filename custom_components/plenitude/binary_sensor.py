"""Binary sensor of a gas supply: the self-reading of the meter is open (the customer area accepts one today).

On between the first and the last day of the window that the customer area gives (``dataAutoletturaDa`` and
``dataAutoletturaA`` of ``storico-letture``), with the two days as attributes; off while there is no window. The
window is read at every sync (a few times a day); the state follows the day also between two syncs.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .api import ROME
from .const import COMMODITY_GAS, CONF_SUPPLY, DOMAIN
from .coordinator import PlenitudeConfigEntry, PlenitudeCoordinator
from .texts import text


async def async_setup_entry(
    hass: HomeAssistant, entry: PlenitudeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    if coordinator.commodity == COMMODITY_GAS:
        async_add_entities([SelfReadingOpen(coordinator)])


class SelfReadingOpen(CoordinatorEntity[PlenitudeCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "autolettura_aperta"

    def __init__(self, coordinator: PlenitudeCoordinator) -> None:
        super().__init__(coordinator)
        key = coordinator.config_entry.data[CONF_SUPPLY]
        self._attr_unique_id = f"{key}_autolettura_aperta"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, key)},
            name=coordinator.config_entry.title,
            manufacturer="Eni Plenitude",
            model=text(coordinator.language, "gas_model"),
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        if data is None:
            return None
        if data.self_reading_from is None or data.self_reading_to is None:
            return False
        return data.self_reading_from <= dt_util.now(ROME).date() <= data.self_reading_to

    @property
    def extra_state_attributes(self) -> dict | None:
        data = self.coordinator.data
        if data is None:
            return None
        return {
            "from": data.self_reading_from.isoformat() if data.self_reading_from else None,
            "to": data.self_reading_to.isoformat() if data.self_reading_to else None,
        }
