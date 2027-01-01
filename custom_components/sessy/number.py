"""Number to read data from Sessy"""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import PERCENTAGE, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from sessypy.devices import (
    SessyDevice,
    SessyMeter,
    SessyStorageDevice,
    SessySystemController,
)
from sessypy.util import SessyConnectionException, SessyNotSupportedException

from .coordinator import SessyCoordinator
from .entity import SessyCoordinatorEntity
from .models import SessyConfigEntry, SessyConnectedDeviceType

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry, async_add_entities
):
    """Set up the Sessy numbers"""

    device: SessyDevice = config_entry.runtime_data.device
    coordinators: list[SessyCoordinator] = config_entry.runtime_data.coordinators

    numbers = []

    if isinstance(device, SessyStorageDevice):
        power_limits = {
            "MIN_POWER": 50,
            "MAX_POWER": 2200,
        }
        if isinstance(device, SessySystemController):
            # TODO fetch this from the API
            power_limits["MAX_POWER"] = 6000

        power_status_coordinator = coordinators[device.get_power_status]
        numbers.append(
            SessyNumberEntity(
                hass,
                config_entry,
                "Power Setpoint",
                power_status_coordinator,
                "sessy.power_setpoint",
                device.set_power_setpoint,
                NumberDeviceClass.POWER,
                UnitOfPower.WATT,
                power_limits["MAX_POWER"] * -1,
                power_limits["MAX_POWER"],
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )

        system_settings_coordinator = coordinators[device.get_system_settings]

        numbers.append(
            SessySettingNumberEntity(
                hass,
                config_entry,
                "Minimum Power",
                system_settings_coordinator,
                "min_power",
                NumberDeviceClass.POWER,
                UnitOfPower.WATT,
                power_limits["MIN_POWER"],
                power_limits["MAX_POWER"] - 200,
                entity_category=EntityCategory.CONFIG,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        numbers.append(
            SessySettingNumberEntity(
                hass,
                config_entry,
                "Maximum Power",
                system_settings_coordinator,
                "max_power",
                NumberDeviceClass.POWER,
                UnitOfPower.WATT,
                power_limits["MIN_POWER"],
                power_limits["MAX_POWER"],
                entity_category=EntityCategory.CONFIG,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )

        # Firmware or hardware-revision specific settings

        settings: dict = system_settings_coordinator.raw_data
        if "error" in settings:
            # TODO Raise a repair if this occurs
            _LOGGER.warning(
                "Sessy settings api returned an error:\n%s\nSome entities might not work until settings are saved in the Sessy portal or web UI.",
                settings["error"],
            )

        # Noise controls
        if not settings.get("disable_noise_level", True):
            numbers.append(
                SessySettingNumberEntity(
                    hass,
                    config_entry,
                    "Noise Level",
                    system_settings_coordinator,
                    "allowed_noise_level",
                    min_value=1,
                    max_value=5,
                    entity_category=EntityCategory.CONFIG,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

        # Eco mode controls (fw 1.6.8+)
        if settings.get("eco_charge_power", None) is not None:
            numbers.append(
                SessySettingNumberEntity(
                    hass,
                    config_entry,
                    "Eco Charge Power",
                    system_settings_coordinator,
                    "eco_charge_power",
                    NumberDeviceClass.POWER,
                    UnitOfPower.WATT,
                    power_limits["MIN_POWER"],
                    power_limits["MAX_POWER"],
                    entity_category=EntityCategory.CONFIG,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )
        if settings.get("eco_charge_hours", None) is not None:
            numbers.append(
                SessySettingNumberEntity(
                    hass,
                    config_entry,
                    "Eco Charge Hours",
                    system_settings_coordinator,
                    "eco_charge_hours",
                    NumberDeviceClass.DURATION,
                    UnitOfTime.HOURS,
                    0,
                    24,
                    entity_category=EntityCategory.CONFIG,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )
        if settings.get("min_soc", None) is not None:
            numbers.append(
                SessySettingNumberEntity(
                    hass,
                    config_entry,
                    "Minimum State of Charge",
                    system_settings_coordinator,
                    "min_soc",
                    None,
                    PERCENTAGE,
                    0,
                    100,
                    entity_category=EntityCategory.CONFIG,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

    elif isinstance(device, SessyMeter):
        grid_target_coordinator = coordinators[device.get_grid_target]
        numbers.append(
            SessyNumberEntity(
                hass,
                config_entry,
                "Grid Target",
                grid_target_coordinator,
                "grid_target",
                device.set_grid_target,
                NumberDeviceClass.POWER,
                UnitOfPower.WATT,
                -20000,
                20000,
                entity_category=EntityCategory.CONFIG,
            )
        )

    async_add_entities(numbers)


class SessyNumberEntity(SessyCoordinatorEntity, NumberEntity):
    """Simple Number entity passing the value along to action_function"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_key,
        action_function: Callable,
        device_class: NumberDeviceClass = None,
        unit_of_measurement=None,
        min_value: float | None = None,
        max_value: float | None = None,
        entity_category: EntityCategory = None,
        transform_function: Callable | None = None,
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
        self._attr_native_unit_of_measurement = unit_of_measurement
        self._attr_native_min_value = min_value
        self._attr_native_max_value = max_value
        self._attr_entity_category = entity_category

        self.action_function: Callable = action_function

    def update_from_cache(self):
        self._attr_native_value = self.cache_value

    async def async_set_native_value(self, value: float):
        try:
            await self.action_function(value)
        except SessyNotSupportedException as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: Not supported by device"
            ) from e

        except SessyConnectionException as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: Connection error"
            ) from e

        except Exception as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: {e.__class__}"
            ) from e

        await self.coordinator.async_refresh()


class SessySettingNumberEntity(SessyNumberEntity):
    """Number entity for updating Sessy system settings"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_key,
        device_class: NumberDeviceClass = None,
        unit_of_measurement=None,
        min_value: float | None = None,
        max_value: float | None = None,
        entity_category: EntityCategory = None,
        transform_function: Callable | None = None,
        connected_device_type: SessyConnectedDeviceType = SessyConnectedDeviceType.SELF,
    ):
        device: SessyStorageDevice = config_entry.runtime_data.device
        action_function = device.set_system_setting

        super().__init__(
            hass,
            config_entry,
            name,
            coordinator,
            data_key,
            action_function,
            device_class,
            unit_of_measurement,
            min_value,
            max_value,
            entity_category,
            transform_function,
            connected_device_type=connected_device_type,
        )

    async def async_set_native_value(self, value: float):
        try:
            await self.action_function(self.data_key, value)
        except SessyNotSupportedException as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: Not supported by device"
            ) from e

        except SessyConnectionException as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: Connection error"
            ) from e

        except Exception as e:
            raise HomeAssistantError(
                f"Setting value for {self.name} failed: {e.__class__}"
            ) from e

        await self.coordinator.async_refresh()
