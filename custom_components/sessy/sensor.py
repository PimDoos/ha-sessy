"""Sensor to read data from Sessy"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import (
    CURRENCY_EURO,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfInformation,
    UnitOfPower,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.event import async_track_time_change
from sessypy.const import SessyModbusState, SessyP1State, SessySystemState
from sessypy.devices import SessyBattery, SessyCTMeter, SessyP1Meter

from .coordinator import SessyCoordinator
from .entity import SessyCoordinatorEntity
from .models import SessyConfigEntry, SessyConnectedDeviceType
from .sessyplus import SessyPlus, total_energy, total_setpoint
from .util import (
    divide_by_hundred_thousand,
    divide_by_thousand,
    enum_to_options_list,
    get_nested_key,
    only_negative_as_positive,
    only_positive,
    status_string_modbus,
    status_string_p1,
    status_string_system_state,
    sum_list,
    transform_on_list,
    unit_interval_to_percentage,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, config_entry: SessyConfigEntry, async_add_entities
):
    """Set up the Sessy sensors"""

    device = config_entry.runtime_data.device
    coordinators = config_entry.runtime_data.coordinators
    device_info = config_entry.runtime_data.device_info
    sensors = []

    # Disable WiFi RSSI sensor if WiFi is not connected on discovery
    network_status_coordinator: SessyCoordinator = coordinators[
        device.get_network_status
    ]
    network_status: dict = network_status_coordinator.raw_data

    if get_nested_key(network_status, "wifi_sta.rssi") is not None:
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "WiFi RSSI",
                network_status_coordinator,
                "wifi_sta.rssi",
                SensorDeviceClass.SIGNAL_STRENGTH,
                SensorStateClass.MEASUREMENT,
                SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
                entity_category=EntityCategory.DIAGNOSTIC,
            )
        )

    for memory_type in ("internal", "external"):
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                f"{memory_type.title()} Memory Available",
                coordinators[device.get_system_info],
                f"{memory_type}_mem_available",
                SensorDeviceClass.DATA_SIZE,
                SensorStateClass.MEASUREMENT,
                UnitOfInformation.BYTES,
                entity_category=EntityCategory.DIAGNOSTIC,
                suggested_unit_of_measurement=UnitOfInformation.KILOBYTES,
            )
        )

    if isinstance(device, SessyBattery):
        # Dynamic Schedule

        # Disable sensors if no schedule is present on discovery
        dynamic_schedule_coordinator: SessyCoordinator = coordinators.get(
            device.get_dynamic_schedule, None
        )
        if dynamic_schedule_coordinator is not None:
            dynamic_schedule: dict = dynamic_schedule_coordinator.raw_data

            if dynamic_schedule.get("dynamic_schedule", None) is not None:
                sensors.append(
                    SessyScheduleSensor(
                        hass,
                        config_entry,
                        "Power Schedule",
                        dynamic_schedule_coordinator,
                        "dynamic_schedule",
                        SensorDeviceClass.POWER,
                        SensorStateClass.MEASUREMENT,
                        UnitOfPower.WATT,
                        schedule_key="power",
                    )
                )

            if dynamic_schedule.get("energy_prices", None) is not None:
                sensors.append(
                    SessyScheduleSensor(
                        hass,
                        config_entry,
                        "Energy Price",
                        dynamic_schedule_coordinator,
                        "energy_prices",
                        None,
                        SensorStateClass.MEASUREMENT,
                        f"{CURRENCY_EURO}/{UnitOfEnergy.KILO_WATT_HOUR}",
                        schedule_key="price",
                        transform_function=divide_by_hundred_thousand,
                    )
                )
        else:
            # Fallback to legacy schedule if dynamic schedule is not supported
            # TODO remove this when legacy schedule is no longer supported

            dynamic_schedule_coordinator: SessyCoordinator = coordinators.get(
                device.get_dynamic_schedule_legacy, None
            )
            if dynamic_schedule_coordinator is not None:
                dynamic_schedule: dict = dynamic_schedule_coordinator.raw_data

                if dynamic_schedule.get("power_strategy", None) is not None:
                    sensors.append(
                        SessyLegacyScheduleSensor(
                            hass,
                            config_entry,
                            "Power Schedule",
                            dynamic_schedule_coordinator,
                            "power_strategy",
                            SensorDeviceClass.POWER,
                            SensorStateClass.MEASUREMENT,
                            UnitOfPower.WATT,
                            schedule_key="power",
                        )
                    )

                if dynamic_schedule.get("energy_prices", None) is not None:
                    sensors.append(
                        SessyLegacyScheduleSensor(
                            hass,
                            config_entry,
                            "Energy Price",
                            dynamic_schedule_coordinator,
                            "energy_prices",
                            None,
                            SensorStateClass.MEASUREMENT,
                            f"{CURRENCY_EURO}/{UnitOfEnergy.KILO_WATT_HOUR}",
                            schedule_key="price",
                            transform_function=divide_by_hundred_thousand,
                        )
                    )

        # Power Status
        power_status_coordinator: SessyCoordinator = coordinators[
            device.get_power_status
        ]
        power_status: dict = power_status_coordinator.raw_data

        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "System State",
                power_status_coordinator,
                "sessy.system_state",
                SensorDeviceClass.ENUM,
                translation_key="battery_system_state",
                transform_function=status_string_system_state,
                options=enum_to_options_list(
                    SessySystemState, status_string_system_state
                ),
                entity_category=EntityCategory.DIAGNOSTIC,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "System State Details",
                power_status_coordinator,
                "sessy.system_state_details",
                entity_category=EntityCategory.DIAGNOSTIC,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "State of Charge",
                power_status_coordinator,
                "sessy.state_of_charge",
                SensorDeviceClass.BATTERY,
                SensorStateClass.MEASUREMENT,
                PERCENTAGE,
                transform_function=unit_interval_to_percentage,
                precision=1,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Power",
                power_status_coordinator,
                "sessy.power",
                SensorDeviceClass.POWER,
                SensorStateClass.MEASUREMENT,
                UnitOfPower.WATT,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Charge Power",
                power_status_coordinator,
                "sessy.power",
                SensorDeviceClass.POWER,
                SensorStateClass.MEASUREMENT,
                UnitOfPower.WATT,
                transform_function=only_negative_as_positive,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Discharge Power",
                power_status_coordinator,
                "sessy.power",
                SensorDeviceClass.POWER,
                SensorStateClass.MEASUREMENT,
                UnitOfPower.WATT,
                transform_function=only_positive,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Frequency",
                power_status_coordinator,
                "sessy.frequency",
                SensorDeviceClass.FREQUENCY,
                SensorStateClass.MEASUREMENT,
                UnitOfFrequency.HERTZ,
                transform_function=divide_by_thousand,
                precision=3,
                connected_device_type=SessyConnectedDeviceType.BATTERY,
            )
        )

        if get_nested_key(power_status, "sessy.inverter_current_ma") is not None:
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Inverter Current",
                    power_status_coordinator,
                    "sessy.inverter_current_ma",
                    SensorDeviceClass.CURRENT,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricCurrent.MILLIAMPERE,
                    suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

        if get_nested_key(power_status, "sessy.pack_voltage") is not None:
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Pack Voltage",
                    power_status_coordinator,
                    "sessy.pack_voltage",
                    SensorDeviceClass.VOLTAGE,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricPotential.MILLIVOLT,
                    suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

        if get_nested_key(power_status, "sessy.external_power") is not None:
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "External Power",
                    power_status_coordinator,
                    "sessy.external_power",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

        # Sessy Energy sensors

        # Fetch API content to check compatibility
        energy_status_coordinator: SessyCoordinator = coordinators[
            device.get_energy_status
        ]
        energy_status: dict = energy_status_coordinator.raw_data
        if energy_status is not None:
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Charged Energy",
                    energy_status_coordinator,
                    "sessy_energy.import_wh",
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL_INCREASING,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Discharged Energy",
                    energy_status_coordinator,
                    "sessy_energy.export_wh",
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL_INCREASING,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

        for phase_id in range(1, 4):
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Renewable Energy Phase {phase_id} Voltage",
                    power_status_coordinator,
                    f"renewable_energy_phase{phase_id}.voltage_rms",
                    SensorDeviceClass.VOLTAGE,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricPotential.MILLIVOLT,
                    suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Renewable Energy Phase {phase_id} Current",
                    power_status_coordinator,
                    f"renewable_energy_phase{phase_id}.current_rms",
                    SensorDeviceClass.CURRENT,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricCurrent.MILLIAMPERE,
                    suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Renewable Energy Phase {phase_id} Power",
                    power_status_coordinator,
                    f"renewable_energy_phase{phase_id}.power",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    connected_device_type=SessyConnectedDeviceType.BATTERY,
                )
            )

            # Metered phase energy sensors

            if energy_status is not None:
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Renewable Energy Phase {phase_id} Imported Energy",
                        energy_status_coordinator,
                        f"energy_phase{phase_id}.import_wh",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL_INCREASING,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                        connected_device_type=SessyConnectedDeviceType.BATTERY,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Renewable Energy Phase {phase_id} Exported Energy",
                        energy_status_coordinator,
                        f"energy_phase{phase_id}.export_wh",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL_INCREASING,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                        connected_device_type=SessyConnectedDeviceType.BATTERY,
                    )
                )

    elif isinstance(device, SessyPlus):
        sensors.extend(_sessy_plus_sensors(hass, config_entry, device, coordinators))

    elif isinstance(device, SessyP1Meter):
        p1_details_coordinator: SessyCoordinator = coordinators.get(
            device.get_p1_details
        )

        if (
            p1_details_coordinator is not None
            and SessyConnectedDeviceType.P1_METER in device_info
        ):
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Status",
                    p1_details_coordinator,
                    "state",
                    SensorDeviceClass.ENUM,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    translation_key="p1_state",
                    transform_function=status_string_p1,
                    options=enum_to_options_list(SessyP1State, status_string_p1),
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                    unique_id_suffix="sensor-P1Status",
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Tariff",
                    p1_details_coordinator,
                    "tariff_indicator",
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                )
            )

            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Power",
                    p1_details_coordinator,
                    "power_total",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                    unique_id_suffix="sensor-P1Power",
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Consuming Power",
                    p1_details_coordinator,
                    "power_consumed",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                    unique_id_suffix="sensor-P1ConsumingPower",
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Producing Power",
                    p1_details_coordinator,
                    "power_produced",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                    unique_id_suffix="sensor-P1ProducingPower",
                )
            )

            for phase_id in range(1, 4):
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Voltage",
                        p1_details_coordinator,
                        f"voltage_l{phase_id}",
                        SensorDeviceClass.VOLTAGE,
                        SensorStateClass.MEASUREMENT,
                        UnitOfElectricPotential.MILLIVOLT,
                        suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Current",
                        p1_details_coordinator,
                        f"current_l{phase_id}",
                        SensorDeviceClass.CURRENT,
                        SensorStateClass.MEASUREMENT,
                        UnitOfElectricCurrent.MILLIAMPERE,
                        precision=0,
                        suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Consuming Power",
                        p1_details_coordinator,
                        f"power_consumed_l{phase_id}",
                        SensorDeviceClass.POWER,
                        SensorStateClass.MEASUREMENT,
                        UnitOfPower.WATT,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Producing Power",
                        p1_details_coordinator,
                        f"power_produced_l{phase_id}",
                        SensorDeviceClass.POWER,
                        SensorStateClass.MEASUREMENT,
                        UnitOfPower.WATT,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )

            for tariff_id in range(1, 3):
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Tariff {tariff_id} Consumed Energy",
                        p1_details_coordinator,
                        f"power_consumed_tariff{tariff_id}",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Tariff {tariff_id} Produced Energy",
                        p1_details_coordinator,
                        f"power_produced_tariff{tariff_id}",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_METER,
                    )
                )

            # Combine tariff 1 and 2 energy into total energy sensors
            sensors.append(
                SessyCombinedSensor(
                    hass,
                    config_entry,
                    "Total Consumed Energy",
                    p1_details_coordinator,
                    ["power_consumed_tariff1", "power_consumed_tariff2"],
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                )
            )
            sensors.append(
                SessyCombinedSensor(
                    hass,
                    config_entry,
                    "Total Produced Energy",
                    p1_details_coordinator,
                    ["power_produced_tariff1", "power_produced_tariff2"],
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    availability_key="state",
                    availability_test_value=SessyP1State.OK,
                    connected_device_type=SessyConnectedDeviceType.P1_METER,
                )
            )

            # Only enable gas meter if data is present
            if SessyConnectedDeviceType.P1_GAS_METER in device_info:
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        "Gas Consumption",
                        p1_details_coordinator,
                        "gas_meter_value",
                        SensorDeviceClass.GAS,
                        SensorStateClass.TOTAL,
                        UnitOfVolume.CUBIC_METERS,
                        transform_function=divide_by_thousand,
                        precision=3,
                        availability_key="state",
                        availability_test_value=SessyP1State.OK,
                        connected_device_type=SessyConnectedDeviceType.P1_GAS_METER,
                        unique_id_suffix="sensor-GasConsumption",
                    )
                )

        # ModBus entities
        modbus_coordinator: SessyCoordinator = coordinators.get(
            device.get_modbus_details, None
        )

        # Only enable if modbus is present and has a valid device_uid
        if (
            modbus_coordinator is not None
            and SessyConnectedDeviceType.MODBUS_METER in device_info
        ):
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Power",
                    modbus_coordinator,
                    "total_power",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    availability_key="state",
                    availability_test_value="MODBUS_OK",
                    connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                    unique_id_suffix="sensor-ModbusTotalPower",
                )
            )

            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Imported Energy",
                    modbus_coordinator,
                    "total_import",
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL_INCREASING,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    availability_key="state",
                    availability_test_value="MODBUS_OK",
                    connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                    unique_id_suffix="sensor-ModbusTotalImportedEnergy",
                )
            )

            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Total Exported Energy",
                    modbus_coordinator,
                    "total_export",
                    SensorDeviceClass.ENERGY,
                    SensorStateClass.TOTAL_INCREASING,
                    UnitOfEnergy.WATT_HOUR,
                    suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    availability_key="state",
                    availability_test_value="MODBUS_OK",
                    connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                    unique_id_suffix="sensor-ModbusTotalExportedEnergy",
                )
            )

            for phase_id in range(1, 4):
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Voltage",
                        modbus_coordinator,
                        f"phase_{phase_id}.voltage",
                        SensorDeviceClass.VOLTAGE,
                        SensorStateClass.MEASUREMENT,
                        UnitOfElectricPotential.MILLIVOLT,
                        suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
                        availability_key="state",
                        availability_test_value="MODBUS_OK",
                        connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                        unique_id_suffix=f"sensor-ModbusPhase{phase_id}Voltage",
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Current",
                        modbus_coordinator,
                        f"phase_{phase_id}.current",
                        SensorDeviceClass.CURRENT,
                        SensorStateClass.MEASUREMENT,
                        UnitOfElectricCurrent.MILLIAMPERE,
                        suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                        availability_key="state",
                        availability_test_value="MODBUS_OK",
                        connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                        unique_id_suffix=f"sensor-ModbusPhase{phase_id}Current",
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Power",
                        modbus_coordinator,
                        f"phase_{phase_id}.power",
                        SensorDeviceClass.POWER,
                        SensorStateClass.MEASUREMENT,
                        UnitOfPower.WATT,
                        availability_key="state",
                        availability_test_value="MODBUS_OK",
                        connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                        unique_id_suffix=f"sensor-ModbusPhase{phase_id}Power",
                    )
                )

            # Diagnostic fields
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Device Type",
                    modbus_coordinator,
                    "device_type",
                    entity_category=EntityCategory.DIAGNOSTIC,
                    connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                    unique_id_suffix="sensor-ModbusDeviceType",
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    "Status",
                    modbus_coordinator,
                    "state",
                    SensorDeviceClass.ENUM,
                    translation_key="modbus_state",
                    entity_category=EntityCategory.DIAGNOSTIC,
                    connected_device_type=SessyConnectedDeviceType.MODBUS_METER,
                    transform_function=status_string_modbus,
                    options=enum_to_options_list(
                        SessyModbusState, status_string_modbus
                    ),
                    unique_id_suffix="sensor-ModbusStatus",
                )
            )

    elif isinstance(device, SessyCTMeter):
        ct_details_coordinator: SessyCoordinator = coordinators[device.get_ct_details]
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Total Power",
                ct_details_coordinator,
                "total_power",
                SensorDeviceClass.POWER,
                SensorStateClass.MEASUREMENT,
                UnitOfPower.WATT,
            )
        )
        for phase_id in range(1, 4):
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Phase {phase_id} Voltage",
                    ct_details_coordinator,
                    f"voltage_l{phase_id}",
                    SensorDeviceClass.VOLTAGE,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricPotential.MILLIVOLT,
                    precision=3,
                    suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Phase {phase_id} Current",
                    ct_details_coordinator,
                    f"current_l{phase_id}",
                    SensorDeviceClass.CURRENT,
                    SensorStateClass.MEASUREMENT,
                    UnitOfElectricCurrent.MILLIAMPERE,
                    precision=3,
                    suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                )
            )
            sensors.append(
                SessySensor(
                    hass,
                    config_entry,
                    f"Phase {phase_id} Power",
                    ct_details_coordinator,
                    f"power_l{phase_id}",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                )
            )

            # Metered phase energy sensors
            # Fetch API content to check compatibility
            energy_status_coordinator: SessyCoordinator = coordinators[
                device.get_energy_status
            ]
            energy_status: dict = energy_status_coordinator.raw_data
            if energy_status is not None:
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Imported Energy",
                        energy_status_coordinator,
                        f"energy_phase{phase_id}.import_wh",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL_INCREASING,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    )
                )
                sensors.append(
                    SessySensor(
                        hass,
                        config_entry,
                        f"Phase {phase_id} Exported Energy",
                        energy_status_coordinator,
                        f"energy_phase{phase_id}.export_wh",
                        SensorDeviceClass.ENERGY,
                        SensorStateClass.TOTAL_INCREASING,
                        UnitOfEnergy.WATT_HOUR,
                        suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                    )
                )

    async_add_entities(sensors)


def _sessy_plus_sensors(
    hass: HomeAssistant,
    config_entry: SessyConfigEntry,
    device: SessyPlus,
    coordinators: dict,
) -> list[SensorEntity]:
    """Sensors for the Sessy Plus, based on the V2 power status API"""
    sensors: list[SensorEntity] = []

    # Dynamic schedule (same API as the Sessy dongle)
    dynamic_schedule_coordinator: SessyCoordinator | None = coordinators.get(
        device.get_dynamic_schedule, None
    )
    if dynamic_schedule_coordinator is not None:
        dynamic_schedule: dict = dynamic_schedule_coordinator.raw_data or {}
        if dynamic_schedule.get("dynamic_schedule", None) is not None:
            sensors.append(
                SessyScheduleSensor(
                    hass,
                    config_entry,
                    "Power Schedule",
                    dynamic_schedule_coordinator,
                    "dynamic_schedule",
                    SensorDeviceClass.POWER,
                    SensorStateClass.MEASUREMENT,
                    UnitOfPower.WATT,
                    schedule_key="power",
                )
            )
        if dynamic_schedule.get("energy_prices", None) is not None:
            sensors.append(
                SessyScheduleSensor(
                    hass,
                    config_entry,
                    "Energy Price",
                    dynamic_schedule_coordinator,
                    "energy_prices",
                    None,
                    SensorStateClass.MEASUREMENT,
                    f"{CURRENCY_EURO}/{UnitOfEnergy.KILO_WATT_HOUR}",
                    schedule_key="price",
                    transform_function=divide_by_hundred_thousand,
                )
            )

    power_status_coordinator: SessyCoordinator = coordinators[device.get_power_status]
    power_status: dict = power_status_coordinator.raw_data or {}

    def power_sensor(name, key, transform=None, **kwargs):
        return SessySensor(
            hass,
            config_entry,
            name,
            power_status_coordinator,
            key,
            SensorDeviceClass.POWER,
            SensorStateClass.MEASUREMENT,
            UnitOfPower.WATT,
            transform_function=transform,
            **kwargs,
        )

    # Battery totals
    sensors.append(
        SessySensor(
            hass,
            config_entry,
            "State of Charge",
            power_status_coordinator,
            "sessy.state_of_charge",
            SensorDeviceClass.BATTERY,
            SensorStateClass.MEASUREMENT,
            PERCENTAGE,
            precision=0,
        )
    )
    sensors.append(power_sensor("Power", "sessy.total_power"))
    sensors.append(
        power_sensor("Charge Power", "sessy.total_power", only_negative_as_positive)
    )
    sensors.append(power_sensor("Discharge Power", "sessy.total_power", only_positive))
    sensors.append(
        power_sensor(
            "Power Setpoint",
            "sessy",
            total_setpoint,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
    )
    sensors.append(
        power_sensor(
            "Override Setpoint",
            "sessy.override_setpoint",
            entity_category=EntityCategory.DIAGNOSTIC,
            enabled_default=False,
        )
    )
    sensors.append(
        power_sensor(
            "Maximum Charge Power",
            "sessy.total_power_range_start",
            only_negative_as_positive,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
    )
    sensors.append(
        power_sensor(
            "Maximum Discharge Power",
            "sessy.total_power_range_end",
            only_positive,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
    )
    if get_nested_key(power_status, "sessy.external_power") is not None:
        sensors.append(power_sensor("External Power", "sessy.external_power"))
    if get_nested_key(power_status, "sessy.pack_voltage") is not None:
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Pack Voltage",
                power_status_coordinator,
                "sessy.pack_voltage",
                SensorDeviceClass.VOLTAGE,
                SensorStateClass.MEASUREMENT,
                UnitOfElectricPotential.MILLIVOLT,
                suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
            )
        )

    # Per inverter (one per grid phase)
    inverters: list = get_nested_key(power_status, "sessy.inverters") or []
    for position, inverter in enumerate(inverters):
        index = inverter.get("index", position)
        label = f"Inverter {index + 1}"
        key = f"sessy.inverters.{position}"
        sensors.append(power_sensor(f"{label} Power", f"{key}.power"))
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                f"{label} Current",
                power_status_coordinator,
                f"{key}.current",
                SensorDeviceClass.CURRENT,
                SensorStateClass.MEASUREMENT,
                UnitOfElectricCurrent.MILLIAMPERE,
                suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            )
        )
        sensors.append(
            power_sensor(
                f"{label} Setpoint",
                f"{key}.actual_setpoint_power",
                entity_category=EntityCategory.DIAGNOSTIC,
            )
        )
        sensors.append(
            power_sensor(
                f"{label} Strategy Setpoint",
                f"{key}.strategy_setpoint_power",
                entity_category=EntityCategory.DIAGNOSTIC,
                enabled_default=False,
            )
        )
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                f"{label} Phase",
                power_status_coordinator,
                f"{key}.phase",
                entity_category=EntityCategory.DIAGNOSTIC,
            )
        )

    # Grid
    sensors.append(
        SessySensor(
            hass,
            config_entry,
            "Frequency",
            power_status_coordinator,
            "grid.frequency",
            SensorDeviceClass.FREQUENCY,
            SensorStateClass.MEASUREMENT,
            UnitOfFrequency.HERTZ,
            transform_function=divide_by_thousand,
            precision=3,
        )
    )
    phase_voltages: list = get_nested_key(power_status, "grid.phase_voltage") or []
    for phase_index in range(len(phase_voltages)):
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                f"Grid Phase {phase_index + 1} Voltage",
                power_status_coordinator,
                f"grid.phase_voltage.{phase_index}",
                SensorDeviceClass.VOLTAGE,
                SensorStateClass.MEASUREMENT,
                UnitOfElectricPotential.MILLIVOLT,
                suggested_unit_of_measurement=UnitOfElectricPotential.VOLT,
            )
        )

    # Solar (PV inputs)
    pv_power: list | None = get_nested_key(power_status, "solar.pv_power")
    if pv_power is not None:
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                "Solar Power",
                power_status_coordinator,
                "solar.pv_power",
                SensorDeviceClass.POWER,
                SensorStateClass.MEASUREMENT,
                UnitOfPower.WATT,
                transform_function=sum_list,
            )
        )
        for pv_index in range(len(pv_power)):
            sensors.append(
                power_sensor(
                    f"Solar {pv_index + 1} Power", f"solar.pv_power.{pv_index}"
                )
            )
    pv_current: list = get_nested_key(power_status, "solar.pv_current") or []
    for pv_index in range(len(pv_current)):
        sensors.append(
            SessySensor(
                hass,
                config_entry,
                f"Solar {pv_index + 1} Current",
                power_status_coordinator,
                f"solar.pv_current.{pv_index}",
                SensorDeviceClass.CURRENT,
                SensorStateClass.MEASUREMENT,
                UnitOfElectricCurrent.MILLIAMPERE,
                suggested_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
            )
        )

    # Energy counters (not available on older firmware)
    energy_status_coordinator: SessyCoordinator | None = coordinators.get(
        device.get_energy_status
    )
    if energy_status_coordinator is not None:
        energy_status: dict = energy_status_coordinator.raw_data or {}

        def energy_sensor(name, key, transform=None):
            return SessySensor(
                hass,
                config_entry,
                name,
                energy_status_coordinator,
                key,
                SensorDeviceClass.ENERGY,
                SensorStateClass.TOTAL_INCREASING,
                UnitOfEnergy.WATT_HOUR,
                suggested_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
                transform_function=transform,
            )

        # import_wh charges the battery, export_wh discharges it
        sessy_energy: dict = energy_status.get("sessy_energy") or {}
        if sessy_energy:
            sensors.append(
                energy_sensor(
                    "Charged Energy",
                    "sessy_energy",
                    partial(total_energy, direction="import_wh"),
                )
            )
            sensors.append(
                energy_sensor(
                    "Discharged Energy",
                    "sessy_energy",
                    partial(total_energy, direction="export_wh"),
                )
            )
        for meter in sessy_energy:
            label = f"Inverter {meter.removeprefix('inverter')}"
            key = f"sessy_energy.{meter}"
            sensors.append(energy_sensor(f"{label} Charged Energy", f"{key}.import_wh"))
            sensors.append(
                energy_sensor(f"{label} Discharged Energy", f"{key}.export_wh")
            )

        solar_energy: dict = energy_status.get("solar_energy") or {}
        if solar_energy:
            sensors.append(
                energy_sensor(
                    "Solar Energy",
                    "solar_energy",
                    partial(total_energy, direction="export_wh"),
                )
            )
        for meter in solar_energy:
            label = f"Solar {meter.removeprefix('phase')}"
            sensors.append(
                energy_sensor(f"{label} Energy", f"solar_energy.{meter}.export_wh")
            )

    return sensors


class SessySensor(SessyCoordinatorEntity, SensorEntity):
    """Sessy Sensor entity"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_key: str,
        device_class: SensorDeviceClass = None,
        state_class: SensorStateClass = None,
        unit_of_measurement=None,
        transform_function: Callable | None = None,
        translation_key: str | None = None,
        options=None,
        entity_category: EntityCategory = None,
        precision: int | None = None,
        suggested_unit_of_measurement=None,
        enabled_default: bool = True,
        availability_key: str | None = None,
        availability_test_value: str | None = None,
        connected_device_type: SessyConnectedDeviceType = SessyConnectedDeviceType.SELF,
        unique_id_suffix: str | None = None,
    ):
        super().__init__(
            hass=hass,
            config_entry=config_entry,
            name=name,
            coordinator=coordinator,
            data_key=data_key,
            transform_function=transform_function,
            translation_key=translation_key,
            availability_key=availability_key,
            availability_test_value=availability_test_value,
            connected_device_type=connected_device_type,
            unique_id_suffix=unique_id_suffix,
        )

        self._attr_device_class = device_class
        self._attr_state_class = state_class
        self._attr_native_unit_of_measurement = unit_of_measurement
        self._attr_entity_category = entity_category

        self._attr_suggested_display_precision = precision
        self._attr_suggested_unit_of_measurement = suggested_unit_of_measurement

        self._attr_options = options

        self._attr_entity_registry_enabled_default = enabled_default

    def update_from_cache(self):
        self._attr_native_value = self.cache_value


class SessyCombinedSensor(SessySensor):
    """Sessy Sensor entity which combines multiple data keys"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_keys: list[str],
        device_class: SensorDeviceClass = None,
        state_class: SensorStateClass = None,
        unit_of_measurement=None,
        transform_function: Callable | None = None,
        translation_key: str | None = None,
        options=None,
        entity_category: EntityCategory = None,
        precision: int | None = None,
        suggested_unit_of_measurement=None,
        enabled_default: bool = True,
        availability_key: str | None = None,
        availability_test_value: str | None = None,
        connected_device_type: SessyConnectedDeviceType = SessyConnectedDeviceType.SELF,
        unique_id_suffix: str | None = None,
    ):
        super().__init__(
            hass=hass,
            config_entry=config_entry,
            name=name,
            coordinator=coordinator,
            data_key="",  # Use root of coordinator data
            device_class=device_class,
            state_class=state_class,
            unit_of_measurement=unit_of_measurement,
            transform_function=transform_function,
            translation_key=translation_key,
            options=options,
            entity_category=entity_category,
            precision=precision,
            suggested_unit_of_measurement=suggested_unit_of_measurement,
            enabled_default=enabled_default,
            availability_key=availability_key,
            availability_test_value=availability_test_value,
            connected_device_type=connected_device_type,
            unique_id_suffix=unique_id_suffix,
        )

        self.data_keys = data_keys

    def update_from_cache(self):
        values = [get_nested_key(self.cache_value, key) for key in self.data_keys]
        available = all(v is not None for v in values)

        self._attr_available = available

        if not available:
            self._attr_native_value = None
            return

        if self.transform_function:
            combined_value = self.transform_function(values)
        else:
            combined_value = sum(values)

        self._attr_native_value = combined_value


class SessyScheduleSensor(SessySensor):
    """
    A sensor that updates its value based on a schedule provided by the Sessy API.
    The complete schedule is exposed via state attributes
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_key,
        device_class: SensorDeviceClass = None,
        state_class: SensorStateClass = None,
        unit_of_measurement=None,
        transform_function: Callable | None = None,
        schedule_key: str | None = None,
        precision: int | None = None,
        enabled_default: bool = True,
    ):
        self.schedule_transform_function = transform_function
        super().__init__(
            hass=hass,
            config_entry=config_entry,
            name=name,
            coordinator=coordinator,
            data_key=data_key,
            transform_function=None,
            device_class=device_class,
            state_class=state_class,
            unit_of_measurement=unit_of_measurement,
            precision=precision,
            enabled_default=enabled_default,
        )

        self.schedule_key = schedule_key

        async def update_schedule(event_time_utc: datetime.datetime | None = None):
            self.update_from_cache()
            self.async_write_ha_state()

        # Update on top of hour
        self.tracker = async_track_time_change(hass, update_schedule, None, "/15", 0)
        self.async_on_remove(self.tracker)

    def update_from_cache(self):
        now = datetime.now(tz=dt.UTC)

        schedule: list = self.cache_value

        if schedule is None:
            self._attr_available = False
            self._attr_native_value = None
            return

        schedule_entries_now = list(
            filter(
                lambda i: (
                    i.get("start_time") <= now.timestamp()
                    and i.get("end_time") > now.timestamp()
                ),
                schedule,
            )
        )

        current_schedule_entry = (
            schedule_entries_now.pop(0) if len(schedule_entries_now) > 0 else None
        )
        if current_schedule_entry is None:
            current_value = None
        else:
            current_value = current_schedule_entry.get(self.schedule_key, None)

            if self.schedule_transform_function:
                current_value = self.schedule_transform_function(current_value)

        self._attr_native_value = current_value
        self._attr_available = self._attr_native_value is not None

        self._attr_extra_state_attributes = {}

        schedule_entry: dict

        prices_attribute = {}

        for schedule_entry in schedule:
            start_date = datetime.fromtimestamp(
                schedule_entry.get("start_time"), tz=dt.UTC
            )
            if self.schedule_transform_function:
                prices_attribute[start_date] = self.schedule_transform_function(
                    schedule_entry.get(self.schedule_key)
                )
            else:
                prices_attribute[start_date] = schedule_entry.get(self.schedule_key)

        self._attr_extra_state_attributes[self.data_key] = prices_attribute


class SessyLegacyScheduleSensor(SessySensor):
    """Sensor that updates based on the Sessy schedule API"""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SessyConfigEntry,
        name: str,
        coordinator: SessyCoordinator,
        data_key,
        device_class: SensorDeviceClass = None,
        state_class: SensorStateClass = None,
        unit_of_measurement=None,
        transform_function: Callable | None = None,
        schedule_key: str | None = None,
        precision: int | None = None,
        enabled_default: bool = True,
    ):
        self.schedule_transform_function = transform_function
        super().__init__(
            hass=hass,
            config_entry=config_entry,
            name=name,
            coordinator=coordinator,
            data_key=data_key,
            transform_function=None,
            device_class=device_class,
            state_class=state_class,
            unit_of_measurement=unit_of_measurement,
            precision=precision,
            enabled_default=enabled_default,
        )

        self.schedule_key = schedule_key

        async def update_schedule(event_time_utc: datetime | None = None):
            self.update_from_cache()
            self.async_write_ha_state()

        # Update on top of hour
        self.tracker = async_track_time_change(hass, update_schedule, None, 0, 0)
        self.async_on_remove(self.tracker)

    def update_from_cache(self):
        now = datetime.now(tz=dt.UTC)

        schedule_today = self.day_schedule()
        schedule_today_values = schedule_today.get(self.schedule_key, [])

        if self.schedule_transform_function:
            current_value = self.schedule_transform_function(
                schedule_today_values[now.hour]
            )
        else:
            current_value = schedule_today_values[now.hour]

        self._attr_native_value = current_value
        self._attr_available = self._attr_native_value is not None

        self._attr_extra_state_attributes = {}
        for schedule in self.cache_value:
            if self.schedule_transform_function:
                self._attr_extra_state_attributes[schedule.get("date")] = (
                    transform_on_list(
                        schedule.get(self.schedule_key),
                        self.schedule_transform_function,
                    )
                )
            else:
                self._attr_extra_state_attributes[schedule.get("date")] = schedule.get(
                    self.schedule_key
                )

    def day_schedule(self, offset: int = 0) -> dict:
        """Get the schedule for a day at specified offset"""
        schedule_date = datetime.now(tz=dt.UTC)
        schedule_date += timedelta(days=offset)
        date_key = schedule_date.strftime("%Y-%m-%d")

        if len(self.cache_value) > 1:
            for day_schedule in self.cache_value:
                if day_schedule.get("date") == date_key:
                    return day_schedule
                else:
                    continue

        return None
