"""BinarySensor to read data from Sessy"""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from sessypy.devices import SessyBattery, SessyDevice

from .coordinator import SessyCoordinator
from .entity import SessyCoordinatorEntity
from .models import SessyConfigEntry, SessyConnectedDeviceType
from .sessyplus import SessyPlus

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry, async_add_entities
):
    """Set up the Sessy binary_sensors"""

    device: SessyDevice = config_entry.runtime_data.device
    coordinators = config_entry.runtime_data.coordinators
    binary_sensors = []

    if isinstance(device, SessyBattery):
        # Power Status
        power_status_coordinator: SessyCoordinator = coordinators[
            device.get_power_status
        ]
        power_status: dict = power_status_coordinator.raw_data

        if "strategy_overridden" in power_status.get("sessy", {}):
            binary_sensors.append(
                SessyBinarySensor(
                    hass,
                    config_entry,
                    "Strategy Override",
                    power_status_coordinator,
                    "sessy.strategy_overridden",
                    BinarySensorDeviceClass.RUNNING,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

    elif isinstance(device, SessyPlus):
        power_status_coordinator: SessyCoordinator = coordinators[
            device.get_power_status
        ]
        power_status: dict = power_status_coordinator.raw_data or {}
        sessy_status: dict = power_status.get("sessy", {})

        if "strategy_overridden" in sessy_status:
            binary_sensors.append(
                SessyBinarySensor(
                    hass,
                    config_entry,
                    "Strategy Override",
                    power_status_coordinator,
                    "sessy.strategy_overridden",
                    BinarySensorDeviceClass.RUNNING,
                    entity_category=EntityCategory.DIAGNOSTIC,
                )
            )

        # Operating state flags (API V2 replaces the system_state enum)
        operating_state_flags = {
            "initialising": ("Initialising", None, EntityCategory.DIAGNOSTIC),
            "standby": ("Standby", None, EntityCategory.DIAGNOSTIC),
            "error": ("Error", BinarySensorDeviceClass.PROBLEM, None),
            "empty": ("Battery Empty", None, None),
            "full": ("Battery Full", None, None),
            "grid_directives_active": (
                "Grid Directive Active",
                None,
                EntityCategory.DIAGNOSTIC,
            ),
            "battery_recovery": (
                "Battery Recovery",
                None,
                EntityCategory.DIAGNOSTIC,
            ),
            "battery_dead": (
                "Battery Dead",
                BinarySensorDeviceClass.PROBLEM,
                EntityCategory.DIAGNOSTIC,
            ),
        }
        operating_state: dict = sessy_status.get("operating_state", {}) or {}
        for flag, (
            name,
            device_class,
            entity_category,
        ) in operating_state_flags.items():
            if flag in operating_state:
                binary_sensors.append(
                    SessyBinarySensor(
                        hass,
                        config_entry,
                        name,
                        power_status_coordinator,
                        f"sessy.operating_state.{flag}",
                        device_class,
                        entity_category=entity_category,
                    )
                )

    async_add_entities(binary_sensors)


class SessyBinarySensor(SessyCoordinatorEntity, BinarySensorEntity):
    """Sessy binary sensor entities"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinatorEntity,
        data_key,
        device_class: BinarySensorDeviceClass = None,
        transform_function: Callable | None = None,
        entity_category: EntityCategory = None,
        enabled_default: bool = True,
        connected_device_type: SessyConnectedDeviceType = SessyConnectedDeviceType.SELF,
    ):
        super().__init__(
            hass=hass,
            config_entry=config_entry,
            name=name,
            coordinator=coordinator,
            data_key=data_key,
            transform_function=transform_function,
            connected_device_type=connected_device_type,
        )

        self._attr_device_class = device_class
        self._attr_entity_category = entity_category

        self._attr_entity_registry_enabled_default = enabled_default

    def update_from_cache(self):
        self._attr_is_on = self.cache_value
