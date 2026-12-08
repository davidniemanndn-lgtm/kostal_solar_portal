"""Binary sensor that reports missing or outdated portal data."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import STALE_AFTER
from .coordinator import KostalConfigEntry, KostalCoordinator
from .sensor import _plant_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KostalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the data problem sensor (one per plant)."""
    coordinator = entry.runtime_data
    async_add_entities(
        KostalDataProblemSensor(coordinator, plant_id) for plant_id in coordinator.data
    )


class KostalDataProblemSensor(CoordinatorEntity[KostalCoordinator], BinarySensorEntity):
    """On when the portal cannot be reached or its data is outdated."""

    _attr_has_entity_name = True
    _attr_translation_key = "data_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: KostalCoordinator, plant_id: int) -> None:
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._attr_unique_id = f"{plant_id}_data_problem"
        self._attr_device_info = _plant_device_info(plant_id, coordinator.data[plant_id])

    @property
    def available(self) -> bool:
        # Must stay available when the portal fails - that is what it reports.
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.problem_since(STALE_AFTER) is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        since = self.coordinator.problem_since(STALE_AFTER)
        newest = self.coordinator.newest_data()
        err = self.coordinator.last_exception
        return {
            "problem_since": since.isoformat() if since else None,
            "newest_data": newest.isoformat() if newest else None,
            "portal_reachable": self.coordinator.last_update_success,
            "last_error": str(err) if err and not self.coordinator.last_update_success else None,
        }
