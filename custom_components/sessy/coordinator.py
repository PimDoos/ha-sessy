"""API Data Update Coordinator for Sessy"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from sessypy.devices import (
    SessyBattery,
    SessyCTMeter,
    SessyDevice,
    SessyMeter,
    SessyP1Meter,
)
from sessypy.util import SessyException, SessyLoginException, SessyNotSupportedException

from .const import (
    COORDINATOR_RETRIES,
    COORDINATOR_RETRY_DELAY,
    COORDINATOR_TIMEOUT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL_POWER,
    SCAN_INTERVAL_OTA_CHECK,
    SCAN_INTERVAL_SCHEDULE,
)
from .models import SessyConfigEntry
from .sessyplus import SessyPlus
from .util import get_nested_key

_LOGGER = logging.getLogger(__name__)


async def setup_coordinators(
    hass, config_entry: SessyConfigEntry, device: SessyDevice
) -> dict[Callable, SessyCoordinator]:
    """Set up the Sessy API coordinators"""
    coordinators = []

    # Get power scan interval from options flow
    if CONF_SCAN_INTERVAL in config_entry.options:
        scan_interval_power = timedelta(
            seconds=config_entry.options.get(CONF_SCAN_INTERVAL)
        )
    else:
        scan_interval_power = DEFAULT_SCAN_INTERVAL_POWER

    # Device independent functions
    coordinators.extend(
        [
            SessyCoordinator(hass, config_entry, device.get_ota_status),
            SessyCoordinator(
                hass, config_entry, device.check_ota, SCAN_INTERVAL_OTA_CHECK
            ),  # Sessy will not check for updates automatically, poll at intervals
            SessyCoordinator(hass, config_entry, device.get_system_info),
            SessyCoordinator(hass, config_entry, device.get_network_status),
        ]
    )

    if isinstance(device, SessyBattery):
        coordinators.extend(
            [
                SessyCoordinator(
                    hass, config_entry, device.get_power_status, scan_interval_power
                ),
                SessyCoordinator(hass, config_entry, device.get_power_strategy),
                SessyCoordinator(hass, config_entry, device.get_system_settings),
            ]
        )
        try:
            await device.get_dynamic_schedule()
            coordinators.append(
                SessyCoordinator(
                    hass,
                    config_entry,
                    device.get_dynamic_schedule,
                    SCAN_INTERVAL_SCHEDULE,
                )
            )
        except SessyNotSupportedException:
            _LOGGER.warning(
                "%s is not using the latest dynamic schedule API, falling back to legacy schedule sensors. Update Sessy to firmware 1.9.2 or later to use the new dynamic schedule API.",
                device.serial_number,
            )
            try:
                # Fallback to legacy dynamic schedule if the new one is not supported
                await device.get_dynamic_schedule_legacy()
                coordinators.append(
                    SessyCoordinator(
                        hass,
                        config_entry,
                        device.get_dynamic_schedule_legacy,
                        SCAN_INTERVAL_SCHEDULE,
                    )
                )
            except SessyNotSupportedException as e:
                _LOGGER.warning(
                    "Dynamic schedule not supported by Sessy device %s. Error: %s",
                    device.serial_number,
                    e,
                )
        except SessyException as e:
            _LOGGER.error(
                "Error while fetching dynamic schedule for Sessy device %s. Error: %s",
                device.serial_number,
                e,
            )

    elif isinstance(device, SessyPlus):
        coordinators.extend(
            [
                SessyCoordinator(
                    hass, config_entry, device.get_power_status, scan_interval_power
                ),
                SessyCoordinator(hass, config_entry, device.get_power_strategy),
                SessyCoordinator(hass, config_entry, device.get_system_settings),
            ]
        )
        try:
            await device.get_dynamic_schedule()
            coordinators.append(
                SessyCoordinator(
                    hass,
                    config_entry,
                    device.get_dynamic_schedule,
                    SCAN_INTERVAL_SCHEDULE,
                )
            )
        except SessyException as e:
            _LOGGER.warning(
                "Dynamic schedule not available for Sessy Plus %s. Error: %s",
                device.serial_number,
                e,
            )
        try:
            await device.get_energy_status()
            coordinators.append(
                SessyCoordinator(hass, config_entry, device.get_energy_status)
            )
        except SessyNotSupportedException:
            _LOGGER.info(
                "Sessy Plus %s has no energy counters. Update its firmware to use them.",
                device.serial_number,
            )
        except SessyException as e:
            raise ConfigEntryNotReady(
                f"Failed to read energy status from Sessy Plus {device.serial_number}"
            ) from e

    elif isinstance(device, SessyP1Meter):
        settings = await device.get_system_settings()
        if settings.get("enable_modbus", False):
            coordinators.append(
                SessyCoordinator(
                    hass, config_entry, device.get_modbus_details, scan_interval_power
                )
            )
        coordinators.append(
            SessyCoordinator(
                hass, config_entry, device.get_p1_details, scan_interval_power
            )
        )

    elif isinstance(device, SessyCTMeter):
        coordinators.append(
            SessyCoordinator(
                hass, config_entry, device.get_ct_details, scan_interval_power
            )
        )

    if isinstance(device, SessyMeter):
        coordinators.append(
            SessyCoordinator(hass, config_entry, device.get_grid_target)
        )

    if isinstance(device, (SessyBattery, SessyCTMeter)):
        coordinators.append(
            SessyCoordinator(hass, config_entry, device.get_energy_status)
        )

    coordinators_dict = {}
    coordinator: SessyCoordinator
    for coordinator in coordinators:
        await coordinator.async_config_entry_first_refresh()
        coordinators_dict[coordinator._device_function] = coordinator

    return coordinators_dict


async def update_coordinator_options(hass, config_entry: SessyConfigEntry):
    """Update the Sessy API coordinators with new options"""
    update_coordinator_functions: list[str] = [
        SessyBattery.get_power_status.__name__,
        SessyCTMeter.get_ct_details.__name__,
        SessyP1Meter.get_p1_details.__name__,
        SessyP1Meter.get_modbus_details.__name__,
    ]

    # Get power scan interval from options flow
    if CONF_SCAN_INTERVAL in config_entry.options:
        scan_interval_power = timedelta(
            seconds=config_entry.options.get(CONF_SCAN_INTERVAL)
        )
    else:
        scan_interval_power = DEFAULT_SCAN_INTERVAL_POWER

    coordinators_dict: dict[Callable, SessyCoordinator] = (
        config_entry.runtime_data.coordinators
    )
    for coordinator_function, coordinator in coordinators_dict.items():
        if coordinator_function.__name__ in update_coordinator_functions:
            _LOGGER.debug(
                "Updating scan interval for coordinator %s to %s",
                coordinator_function.__name__,
                scan_interval_power,
            )
            coordinator.update_interval = scan_interval_power


async def refresh_coordinators(config_entry: SessyConfigEntry):
    """Refresh all coordinators for a config entry"""
    coordinators_dict: dict[Callable, SessyCoordinator] = (
        config_entry.runtime_data.coordinators
    )
    for coordinator in coordinators_dict.values():
        await coordinator.async_refresh()


class SessyCoordinator(DataUpdateCoordinator):
    """Sessy API coordinator"""

    def __init__(
        self,
        hass,
        config_entry,
        device_function: Callable,
        update_interval: timedelta | dict = DEFAULT_SCAN_INTERVAL,
    ):
        """Initialize coordinator"""
        super().__init__(
            hass,
            _LOGGER,
            # Name of the data. For logging purposes.
            name=device_function.__name__,
            config_entry=config_entry,
            # Polling interval. Will only be polled if there are subscribers.
            update_interval=update_interval,
            # Set always_update to `False` if the data returned from the
            # api can be compared via `__eq__` to avoid duplicate updates
            # being dispatched to listeners
            always_update=False,
        )
        self._device_function = device_function
        self._raw_data = {}

    async def _async_setup(self):
        """Set up the coordinator

        This is the place to set up your coordinator,
        or to load data, that only needs to be loaded once.

        This method will be called automatically during
        coordinator.async_config_entry_first_refresh.
        """
        await self._async_update_data()

    async def _async_update_data(self):
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """
        for retry in range(COORDINATOR_RETRIES):
            try:
                # Note: asyncio.TimeoutError and aiohttp.ClientError are already
                # handled by the data update coordinator.
                async with asyncio.timeout(COORDINATOR_TIMEOUT):
                    data = await self._device_function()

                contexts: list[SessyEntityContext] = set(self.async_contexts())
                flattened_data = {}
                for context in contexts:
                    flattened_data[context] = context.apply(data)

                self._raw_data = data
                return flattened_data

            except SessyLoginException as err:
                # Raising ConfigEntryAuthFailed will cancel future updates
                # and start a config flow with SOURCE_REAUTH (async_step_reauth)
                raise ConfigEntryAuthFailed from err
            except Exception as err:
                if retry == COORDINATOR_RETRIES - 1:
                    raise UpdateFailed(
                        f"Error communicating with Sessy API after {COORDINATOR_RETRIES} retries. {err}"
                    ) from err
                else:
                    _LOGGER.debug(
                        "Error communicating with Sessy API, retrying in %s seconds. %s",
                        COORDINATOR_RETRY_DELAY,
                        err,
                    )
                    await asyncio.sleep(COORDINATOR_RETRY_DELAY)
                    continue

    def get_data(self):
        """Return the processed data from the last update"""
        return self.data

    @property
    def raw_data(self):
        """Return the raw data from the last update"""
        return self._raw_data


class SessyEntityContext:
    """Context for a Sessy entity to extract data from the coordinator's data"""

    def __init__(
        self,
        data_key: str,
        transform_function: Callable | None = None,
        availability_key: str | None = None,
        availability_test_value: str | None = None,
    ):
        self.data_key = data_key
        self.transform_function = transform_function
        self.availability_key = availability_key
        self.availability_test_value = availability_test_value

    def apply(self, data) -> tuple[Any, bool]:
        """Apply the context to the data and return the value and availability"""
        value = get_nested_key(data, self.data_key)
        if self.transform_function:
            value = self.transform_function(value)
        if self.availability_key:
            availability_value = get_nested_key(data, self.availability_key)
            available = availability_value == self.availability_test_value
        else:
            available = value is not None
        return value, available
