"""The Sessy integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from sessypy.util import (
    SessyConnectionException,
    SessyLoginException,
    SessyNotSupportedException,
)

from .const import DOMAIN
from .coordinator import (
    refresh_coordinators,
    setup_coordinators,
    update_coordinator_options,
)
from .device import generate_device_info
from .models import SessyConfigEntry, SessyRuntimeData
from .services import async_setup_services
from .sessyplus import get_device

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.SELECT,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.TIME,
    Platform.UPDATE,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Sessy actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry
) -> bool:
    """Set up Sessy from a config entry."""

    host = config_entry.data.get(CONF_HOST)

    _LOGGER.debug("Connecting to Sessy device at %s", host)
    try:
        device = await get_device(
            host=host,
            username=config_entry.data.get(CONF_USERNAME),
            password=config_entry.data.get(CONF_PASSWORD),
        )

        # Prevent duplicate entries in older setups
        if not config_entry.unique_id:
            config_entry.unique_id = device.serial_number

    except SessyLoginException as e:
        raise ConfigEntryAuthFailed(
            f"Failed to connect to Sessy device at {host}: Authentication failed"
        ) from e
    except SessyNotSupportedException as e:
        raise ConfigEntryNotReady(
            f"Failed to connect to Sessy device at {host}: Device not supported"
        ) from e
    except SessyConnectionException as e:
        raise ConfigEntryNotReady(
            f"Failed to connect to Sessy device at {host}: Network error"
        ) from e

    if device is None:
        raise ConfigEntryNotReady(
            f"Failed to connect to Sessy device at {host}: Device type discovery failed"
        )
    else:
        _LOGGER.info(
            "Connection to %s at %s successful", device.__class__.__name__, device.host
        )

    coordinators = await setup_coordinators(hass, config_entry, device)

    config_entry.runtime_data = SessyRuntimeData(
        device=device,
        coordinators=coordinators,
        device_info=await generate_device_info(
            hass, config_entry, device, coordinators
        ),
    )

    config_entry.add_update_listener(listener=update_coordinator_options)

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    # Refresh data once more to populate flattened data
    await refresh_coordinators(config_entry)

    return True


async def async_unload_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry
) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        config_entry, PLATFORMS
    )
    await config_entry.runtime_data.device.close()
    return unload_ok
