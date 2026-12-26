"""Actions for the Sessy integration."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from sessypy.util import SessyException

from .const import DOMAIN
from .models import SessyConfigEntry
from .sessyplus import (
    SESSY_PLUS_INVERTER_MAX_POWER,
    SessyPlus,
    inverter_index_by_phase,
)

SERVICE_SET_PHASE_SETPOINTS = "set_phase_setpoints"

# Grid phase per action field
PHASE_FIELDS = {"phase_1": 1, "phase_2": 2, "phase_3": 3}

SET_PHASE_SETPOINTS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        **{
            vol.Required(field): vol.All(
                vol.Coerce(int),
                vol.Range(
                    min=-SESSY_PLUS_INVERTER_MAX_POWER,
                    max=SESSY_PLUS_INVERTER_MAX_POWER,
                ),
            )
            for field in PHASE_FIELDS
        },
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Sessy actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_PHASE_SETPOINTS,
        _async_set_phase_setpoints,
        schema=SET_PHASE_SETPOINTS_SCHEMA,
    )


def _get_sessy_plus_entry(hass: HomeAssistant, device_id: str) -> SessyConfigEntry:
    """Return the loaded config entry of the Sessy Plus with this device ID"""
    device_entry = dr.async_get(hass).async_get(device_id)
    if device_entry is not None:
        entry = hass.config_entries.async_get_entry(device_entry.config_entry_id)
        if (
            entry is not None
            and entry.domain == DOMAIN
            and entry.state is ConfigEntryState.LOADED
            and isinstance(entry.runtime_data.device, SessyPlus)
        ):
            return entry
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="not_a_sessy_plus"
    )


async def _async_set_phase_setpoints(call: ServiceCall) -> None:
    """Set the setpoint of all three phases of a Sessy Plus in one request"""
    entry = _get_sessy_plus_entry(call.hass, call.data[ATTR_DEVICE_ID])
    device: SessyPlus = entry.runtime_data.device
    coordinator = entry.runtime_data.coordinators[device.get_power_status]

    inverters = inverter_index_by_phase(coordinator.raw_data)
    if set(inverters) != set(PHASE_FIELDS.values()):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="phases_unknown"
        )

    try:
        await device.set_power_setpoint_distributed(
            {
                inverters[phase]: call.data[field]
                for field, phase in PHASE_FIELDS.items()
            }
        )
    except SessyException as e:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="set_phase_setpoints_failed",
            translation_placeholders={"error": str(e) or type(e).__name__},
        ) from e

    await coordinator.async_refresh()
