"""Sensors for the KOSTAL Solar Portal integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_PRICE_FEED_IN,
    CONF_PRICE_GRID,
    CONF_PRICE_OWN,
    DEFAULT_PRICE_FEED_IN,
    DEFAULT_PRICE_GRID,
    DEFAULT_PRICE_OWN,
    DOMAIN,
    PORTAL_ORIGIN,
    price_in_euro,
)
from .coordinator import KostalConfigEntry, KostalCoordinator, PlantData

ENERGY_KEYS: tuple[str, ...] = (
    "total_yield",
    "feed_in_yield",
    "self_consumption_yield",
    "total_consumption_yield",
    "grid_consumption_yield",
    "battery_consumption_yield",
    "pv_consumption_yield",
    "battery_charge_yield",
)

# Power series names with a translation. Unknown series still get a sensor.
KNOWN_POWER_KEYS: frozenset[str] = frozenset(
    {
        "battery_charge_power",
        "battery_consumption_power",
        "grid_consumption_power",
        "grid_feed_in_power",
        "feed_in_power",
        "pv_consumption_power",
        "home_consumption_power",
        "total_consumption_power",
        "self_consumption_power",
        "pv_power",
        "generation_power",
        "total_power",
        "grid_feedin_power",
        "ev_total_consumption_power",
    }
)
# Series the portal delivers for plants with battery; created even if the
# first refresh happens to return no values (e.g. right after midnight).
DEFAULT_POWER_KEYS: tuple[str, ...] = (
    "battery_charge_power",
    "battery_consumption_power",
    "ev_total_consumption_power",
    "grid_consumption_power",
    "grid_feedin_power",
    "home_consumption_power",
    "pv_consumption_power",
    "power_reduction_percentage",
)
# Series in the "power" chart that are not power values.
SKIPPED_POWER_KEYS: frozenset[str] = frozenset({"state_of_charge"})
PERCENT_POWER_KEYS: frozenset[str] = frozenset({"power_reduction_percentage"})
# PV generation is not delivered directly; it is the sum of where the PV power goes.
PV_PARTS: tuple[str, ...] = ("pv_consumption_power", "battery_charge_power", "grid_feedin_power")


def _pv_power(data: PlantData) -> float | None:
    parts = [data.power[k] for k in PV_PARTS if k in data.power]
    return sum(parts) if parts else None


@dataclass(frozen=True, kw_only=True)
class PlantSensorDescription(SensorEntityDescription):
    """Describes a plant sensor."""

    value_fn: Callable[[PlantData], Any]


def _cost(energy: dict[str, float], prices: tuple[float, float, float]) -> float | None:
    """Electricity cost from energy values in Wh: grid + own PV/battery - feed-in."""
    if "grid_consumption_yield" not in energy:
        return None
    grid, own, feed_in = prices
    kwh = {k: v / 1000 for k, v in energy.items()}
    cost = (
        kwh.get("grid_consumption_yield", 0) * grid
        + (kwh.get("pv_consumption_yield", 0) + kwh.get("battery_consumption_yield", 0)) * own
        - kwh.get("feed_in_yield", 0) * feed_in
    )
    return round(cost, 2)


def _plant_descriptions(
    sample: PlantData, prices: Callable[[], tuple[float, float, float]]
) -> list[PlantSensorDescription]:
    currency = sample.info.get("currency") or "EUR"
    descriptions: list[PlantSensorDescription] = [
        PlantSensorDescription(
            key=f"cost_{period}",
            translation_key=f"cost_{period}",
            device_class=SensorDeviceClass.MONETARY,
            # completed periods are fixed values, no long-term statistics
            state_class=SensorStateClass.TOTAL if running else None,
            native_unit_of_measurement=currency,
            suggested_display_precision=2,
            value_fn=lambda d, attr=attr: _cost(getattr(d, attr), prices()),
        )
        for period, attr, running in (
            ("today", "energy_today", True),
            ("month", "energy_month", True),
            ("year", "energy_year", True),
            ("billing", "energy_billing", True),
            ("yesterday", "energy_yesterday", False),
            ("last_month", "energy_last_month", False),
            ("last_year", "energy_last_year", False),
            ("yesterday_prev_year", "energy_yesterday_prev_year", False),
            ("last_month_prev_year", "energy_last_month_prev_year", False),
        )
    ]
    descriptions += [
        PlantSensorDescription(
            key="status",
            translation_key="status",
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda d: d.status,
        ),
        PlantSensorDescription(
            key="last_data",
            translation_key="last_data",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda d: d.power_timestamp,
        ),
        PlantSensorDescription(
            key="yield_month",
            translation_key="yield_month",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
            suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            suggested_display_precision=1,
            value_fn=lambda d: d.yield_month,
        ),
        PlantSensorDescription(
            key="yield_year",
            translation_key="yield_year",
            device_class=SensorDeviceClass.ENERGY,
            state_class=SensorStateClass.TOTAL_INCREASING,
            native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
            suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            suggested_display_precision=0,
            value_fn=lambda d: d.yield_year,
        ),
    ]
    for key in ENERGY_KEYS:
        descriptions.append(
            PlantSensorDescription(
                key=f"today_{key}",
                translation_key=f"today_{key}",
                device_class=SensorDeviceClass.ENERGY,
                state_class=SensorStateClass.TOTAL_INCREASING,
                native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
                suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                suggested_display_precision=2,
                value_fn=lambda d, k=key: d.energy_today.get(k),
            )
        )
    # PV power is always offered (computed from the parts).
    descriptions.append(
        PlantSensorDescription(
            key="power_pv_generation",
            translation_key="power_pv_generation",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
            suggested_display_precision=0,
            value_fn=_pv_power,
        )
    )
    for key in sorted(set(sample.power) | set(DEFAULT_POWER_KEYS)):
        if key in SKIPPED_POWER_KEYS:
            continue
        if key in PERCENT_POWER_KEYS:
            descriptions.append(
                PlantSensorDescription(
                    key=f"power_{key}",
                    translation_key=f"power_{key}",
                    state_class=SensorStateClass.MEASUREMENT,
                    native_unit_of_measurement=PERCENTAGE,
                    suggested_display_precision=0,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    value_fn=lambda d, k=key: d.power.get(k),
                )
            )
            continue
        naming: dict[str, Any] = (
            {"translation_key": f"power_{key}"}
            if key in KNOWN_POWER_KEYS
            else {"name": key.replace("_", " ").capitalize()}
        )
        descriptions.append(
            PlantSensorDescription(
                key=f"power_{key}",
                **naming,
                device_class=SensorDeviceClass.POWER,
                state_class=SensorStateClass.MEASUREMENT,
                native_unit_of_measurement=UnitOfPower.WATT,
                suggested_display_precision=0,
                value_fn=lambda d, k=key: d.power.get(k),
            )
        )
    return descriptions


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KostalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors."""
    coordinator = entry.runtime_data

    def prices() -> tuple[float, float, float]:
        opts = entry.options
        return (
            price_in_euro(opts, CONF_PRICE_GRID, DEFAULT_PRICE_GRID),
            price_in_euro(opts, CONF_PRICE_OWN, DEFAULT_PRICE_OWN),
            price_in_euro(opts, CONF_PRICE_FEED_IN, DEFAULT_PRICE_FEED_IN),
        )

    entities: list[SensorEntity] = []
    for plant_id, plant in coordinator.data.items():
        for description in _plant_descriptions(plant, prices):
            entities.append(KostalPlantSensor(coordinator, plant_id, description))
        for device_id in plant.devices:
            entities.append(KostalBatterySocSensor(coordinator, plant_id, device_id))
            entities.append(KostalLastContactSensor(coordinator, plant_id, device_id))
    async_add_entities(entities)


def _plant_device_info(plant_id: int, plant: PlantData) -> DeviceInfo:
    capacity = plant.info.get("installedCapacity")
    return DeviceInfo(
        identifiers={(DOMAIN, f"plant_{plant_id}")},
        name=plant.info.get("name") or f"PV-Anlage {plant_id}",
        manufacturer="KOSTAL Solar Electric",
        model=f"PV plant {capacity / 1000:.2f} kWp" if capacity else "PV plant",
        configuration_url=f"{PORTAL_ORIGIN}/plant/{plant_id}/chart-data-dashboard",
    )


class KostalPlantSensor(CoordinatorEntity[KostalCoordinator], SensorEntity):
    """Sensor with a value of a whole plant."""

    _attr_has_entity_name = True
    entity_description: PlantSensorDescription

    def __init__(
        self, coordinator: KostalCoordinator, plant_id: int, description: PlantSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._plant_id = plant_id
        self._attr_unique_id = f"{plant_id}_{description.key}"
        self._attr_device_info = _plant_device_info(plant_id, coordinator.data[plant_id])
        if description.key == "cost_billing":
            start = coordinator.data[plant_id].billing_start
            self._attr_translation_placeholders = {
                "start": start.strftime("%d.%m.%Y") if start else "-"
            }

    @property
    def available(self) -> bool:
        return super().available and self._plant_id in self.coordinator.data

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator.data[self._plant_id])


class _KostalDeviceSensor(CoordinatorEntity[KostalCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator: KostalCoordinator, plant_id: int, device_id: int, key: str) -> None:
        super().__init__(coordinator)
        self._plant_id = plant_id
        self._device_id = device_id
        self._attr_unique_id = f"{plant_id}_{device_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"device_{device_id}")},
            name=f"Wechselrichter {device_id}",
            manufacturer="KOSTAL Solar Electric",
            model="Inverter",
        )

    @property
    def _device(self):
        plant = self.coordinator.data.get(self._plant_id)
        return plant.devices.get(self._device_id) if plant else None

    @property
    def available(self) -> bool:
        return super().available and self._device is not None


class KostalBatterySocSensor(_KostalDeviceSensor):
    """Battery state of charge."""

    _attr_translation_key = "battery_soc"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: KostalCoordinator, plant_id: int, device_id: int) -> None:
        super().__init__(coordinator, plant_id, device_id, "battery_soc")

    @property
    def native_value(self) -> float | None:
        device = self._device
        return device.battery_soc if device else None


class KostalLastContactSensor(_KostalDeviceSensor):
    """Last time the inverter reported to the portal."""

    _attr_translation_key = "last_contact"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: KostalCoordinator, plant_id: int, device_id: int) -> None:
        super().__init__(coordinator, plant_id, device_id, "last_contact")

    @property
    def native_value(self):
        device = self._device
        return device.last_contact if device else None
