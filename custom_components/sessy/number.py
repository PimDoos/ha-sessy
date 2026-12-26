"""Number to read data from Sessy"""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import PERCENTAGE, UnitOfPower, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from sessypy.devices import SessyBattery, SessyDevice, SessyMeter
from sessypy.util import SessyConnectionException, SessyNotSupportedException

from .coordinator import SessyCoordinator
from .entity import SessyCoordinatorEntity
from .models import SessyConfigEntry, SessyConnectedDeviceType
from .sessyplus import (
    SESSY_PLUS_INVERTER_MAX_POWER,
    SESSY_PLUS_MAX_POWER,
    SessyPlus,
    total_setpoint,
)
from .util import get_nested_key

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry, async_add_entities
):
    """Set up the Sessy numbers"""

    device: SessyDevice = config_entry.runtime_data.device
    coordinators: list[SessyCoordinator] = config_entry.runtime_data.coordinators

    numbers = []

    if isinstance(device, (SessyBattery, SessyPlus)):
        is_plus = isinstance(device, SessyPlus)
        # The Sessy Plus has no separate battery device in the registry
        battery_device_type = (
            SessyConnectedDeviceType.SELF
            if is_plus
            else SessyConnectedDeviceType.BATTERY
        )
        max_setpoint = SESSY_PLUS_MAX_POWER if is_plus else 2200
        max_inverter_power = SESSY_PLUS_INVERTER_MAX_POWER if is_plus else 2200

        power_status_coordinator = coordinators[device.get_power_status]
        numbers.append(
            SessyNumberEntity(
                hass,
                config_entry,
                "Power Setpoint",
                power_status_coordinator,
                "sessy" if is_plus else "sessy.power_setpoint",
                device.set_power_setpoint,
                NumberDeviceClass.POWER,
                UnitOfPower.WATT,
                -max_setpoint,
                max_setpoint,
                transform_function=total_setpoint if is_plus else None,
                connected_device_type=battery_device_type,
            )
        )

        if is_plus:
            # Setpoint per inverter (one inverter per grid phase)
            inverters: list = (
                get_nested_key(power_status_coordinator.raw_data, "sessy.inverters")
                or []
            )
            for position, inverter in enumerate(inverters):
                index = inverter.get("index", position)
                numbers.append(
                    SessyNumberEntity(
                        hass,
                        config_entry,
                        f"Inverter {index + 1} Setpoint",
                        power_status_coordinator,
                        f"sessy.inverters.{position}.actual_setpoint_power",
                        _distributed_setpoint_action(
                            device, power_status_coordinator, index
                        ),
                        NumberDeviceClass.POWER,
                        UnitOfPower.WATT,
                        -SESSY_PLUS_INVERTER_MAX_POWER,
                        SESSY_PLUS_INVERTER_MAX_POWER,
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
                50,
                max_inverter_power if is_plus else 2000,
                entity_category=EntityCategory.CONFIG,
                connected_device_type=battery_device_type,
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
                50,
                max_inverter_power,
                entity_category=EntityCategory.CONFIG,
                connected_device_type=battery_device_type,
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
                    connected_device_type=battery_device_type,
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
                    50,
                    max_setpoint,
                    entity_category=EntityCategory.CONFIG,
                    connected_device_type=battery_device_type,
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
                    connected_device_type=battery_device_type,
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
                    connected_device_type=battery_device_type,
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


def _distributed_setpoint_action(
    device: SessyPlus, power_status_coordinator: SessyCoordinator, inverter_index: int
) -> Callable:
    """Return an action that sets one inverter's setpoint (Sessy Plus).

    The other inverters keep their current setpoint, so the full
    distributed setpoint is sent every time.
    """

    async def set_inverter_setpoint(value: float):
        inverters: list = (
            get_nested_key(power_status_coordinator.raw_data, "sessy.inverters") or []
        )
        setpoints: dict[int, int] = {}
        for position, inverter in enumerate(inverters):
            index = inverter.get("index", position)
            setpoints[index] = int(inverter.get("actual_setpoint_power") or 0)
        setpoints[inverter_index] = int(value)
        return await device.set_power_setpoint_distributed(setpoints)

    return set_inverter_setpoint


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
        device: SessyBattery = config_entry.runtime_data.device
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
