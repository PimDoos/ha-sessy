"""Sessy Plus device support (local API V2).

The Sessy Plus (serial numbers starting with "S") is not recognised by
sessypy. This module adds a device class for it on top of sessypy's
HTTP client, so the rest of the integration can treat it like any other
SessyDevice.
"""

from __future__ import annotations

import logging
from enum import StrEnum

from sessypy.api import SessyApi
from sessypy.devices import SessyDevice, get_sessy_device

_LOGGER = logging.getLogger(__name__)

SESSY_PLUS_SERIAL_PREFIX = "S"

# Power limits of the Sessy Plus: 3 inverters (one per phase) of 2500 W each
SESSY_PLUS_INVERTER_MAX_POWER = 2500
SESSY_PLUS_MAX_POWER = 3 * SESSY_PLUS_INVERTER_MAX_POWER


class SessyPlusApiCommand(StrEnum):
    """API endpoints used by the Sessy Plus"""

    DYNAMIC_SCHEDULE = "api/v2/dynamic/schedule"
    ENERGY_STATUS = "api/v2/energy/status"
    NETWORK_STATUS = "api/v1/network/status"
    OTA_CHECK = "api/v1/ota/check"
    OTA_START = "api/v1/ota/start"
    OTA_STATUS = "api/v1/ota/status"
    POWER_SETPOINT = "api/v1/power/setpoint"
    POWER_STATUS = "api/v2/power/status"
    POWER_STRATEGY = "api/v1/power/active_strategy"
    SYSTEM_INFO = "api/v1/system/info"
    SYSTEM_RESTART = "api/v1/system/restart"
    SYSTEM_SETTINGS = "api/v1/system/settings"


class SessyPlusPowerStrategy(StrEnum):
    """Power strategies supported by the Sessy Plus (no Sessy Connect)"""

    API = "POWER_STRATEGY_API"
    NOM = "POWER_STRATEGY_NOM"
    ROI = "POWER_STRATEGY_ROI"
    IDLE = "POWER_STRATEGY_IDLE"
    ECO = "POWER_STRATEGY_ECO"


class SessyPlus(SessyDevice):
    """Sessy Plus home battery with three integrated inverters"""

    def __init__(self, api: SessyApi, serial_number: str | None = None):
        super().__init__(api)
        if serial_number:
            self._serial_number = serial_number.upper()

    @property
    def model(self) -> str:
        return "Sessy Plus"

    async def get_ota_status(self):
        return await self.api.get(SessyPlusApiCommand.OTA_STATUS)

    async def check_ota(self):
        return await self.api.get(SessyPlusApiCommand.OTA_CHECK)

    async def install_ota(self, target):
        return await self.api.post(
            SessyPlusApiCommand.OTA_START, {"target": str(target)}
        )

    async def get_network_status(self):
        return await self.api.get(SessyPlusApiCommand.NETWORK_STATUS)

    async def get_system_info(self):
        return await self.api.get(SessyPlusApiCommand.SYSTEM_INFO)

    async def get_system_settings(self):
        return await self.api.get(SessyPlusApiCommand.SYSTEM_SETTINGS)

    async def set_system_settings(self, settings):
        return await self.api.post(SessyPlusApiCommand.SYSTEM_SETTINGS, settings)

    async def restart(self):
        return await self.api.post(SessyPlusApiCommand.SYSTEM_RESTART)

    async def get_power_status(self):
        """Power status (API V2): totals, per inverter, grid and solar"""
        return await self.api.get(SessyPlusApiCommand.POWER_STATUS)

    async def get_energy_status(self):
        """Energy totals (API V2): per inverter, and per phase for solar and backup.

        Not available on older firmware (raises SessyNotSupportedException).
        """
        return await self.api.get(SessyPlusApiCommand.ENERGY_STATUS)

    async def get_power_strategy(self):
        return await self.api.get(SessyPlusApiCommand.POWER_STRATEGY)

    async def set_power_strategy(self, strategy: SessyPlusPowerStrategy):
        return await self.api.post(
            SessyPlusApiCommand.POWER_STRATEGY, {"strategy": str(strategy)}
        )

    async def set_power_setpoint(self, setpoint: int):
        """Set the total AC setpoint in W (positive discharges, negative charges).

        Only effective while the API power strategy is active.
        """
        return await self.api.post(
            SessyPlusApiCommand.POWER_SETPOINT, {"setpoint": int(setpoint)}
        )

    async def set_power_setpoint_distributed(self, setpoints: dict[int, int]):
        """Set the AC setpoint per inverter, as {inverter_index: setpoint_w}"""
        return await self.api.post(
            SessyPlusApiCommand.POWER_SETPOINT,
            {
                "distributed": [
                    {"inverter_index": index, "setpoint": int(setpoint)}
                    for index, setpoint in setpoints.items()
                ]
            },
        )

    async def get_dynamic_schedule(self):
        return await self.api.get(SessyPlusApiCommand.DYNAMIC_SCHEDULE)


def total_setpoint(sessy: dict | None) -> float | None:
    """Total setpoint from the "sessy" part of the V2 power status.

    Firmware renamed total_setpoint to total_setpoint_power. Either can be null
    while a setpoint is active, so fall back to the sum over the inverters.
    """
    if not sessy:
        return None
    for key in ("total_setpoint_power", "total_setpoint"):
        if sessy.get(key) is not None:
            return sessy[key]
    return sum(
        inverter.get("actual_setpoint_power") or 0
        for inverter in sessy.get("inverters") or []
    )


def total_energy(meters: dict | None, direction: str) -> float | None:
    """Sum import_wh or export_wh over all inverters or phases.

    Returns None if a value is missing, so a total never drops temporarily.
    """
    if not meters:
        return None
    values = [(meter or {}).get(direction) for meter in meters.values()]
    return None if None in values else sum(values)


def inverter_index_by_phase(power_status: dict | None) -> dict[int, int]:
    """Map grid phase (1-3) to inverter index, as reported by the Sessy Plus"""
    sessy = (power_status or {}).get("sessy") or {}
    return {
        int(inverter["phase"]): inverter.get("index", position)
        for position, inverter in enumerate(sessy.get("inverters") or [])
        if inverter.get("phase") is not None
    }


async def get_sessy_plus_device(
    host: str, username: str, password: str
) -> SessyPlus | None:
    """Return a SessyPlus if the device at host is a Sessy Plus, otherwise None"""
    api = SessyApi(host, username, password)
    try:
        system_info: dict = await api.get(SessyPlusApiCommand.SYSTEM_INFO)
    except Exception:
        await api.close()
        raise

    serial_number = str(system_info.get("self_serial") or "")
    if not serial_number or serial_number == "unknown":
        serial_number = username or ""

    if serial_number.upper().startswith(SESSY_PLUS_SERIAL_PREFIX):
        _LOGGER.debug("Detected Sessy Plus with serial number %s", serial_number)
        return SessyPlus(api, serial_number)

    await api.close()
    return None


async def get_device(host: str, username: str, password: str) -> SessyDevice:
    """Connect to a Sessy device, including the Sessy Plus.

    The Sessy Plus is detected first, so sessypy does not log an
    "unknown device type" error for it.
    """
    device = await get_sessy_plus_device(host, username, password)
    if device is not None:
        return device
    return await get_sessy_device(host=host, username=username, password=password)
