"""Sensors: state, battery, last run, last error, diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE, EntityCategory, UnitOfElectricPotential, UnitOfTime,
)
from homeassistant.util import dt as dt_util

from .entity import RobotEntity
from .protocol import ERRORS, STATE_UNKNOWN_CODE, STATES, RobotData


@dataclass(frozen=True, kw_only=True)
class RobotSensor(SensorEntityDescription):
    value: Callable[[RobotData], str | int | float | datetime | None]


def _local(moment: datetime | None) -> datetime | None:
    """The mower keeps local time, set by Home Assistant at every start."""
    return moment and moment.replace(tzinfo=dt_util.get_default_time_zone())


SENSORS = (
    RobotSensor(
        key="state",
        device_class=SensorDeviceClass.ENUM,
        options=[*STATES.values(), STATE_UNKNOWN_CODE],
        value=lambda d: d.state,
    ),
    RobotSensor(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value=lambda d: d.battery,
    ),
    RobotSensor(
        key="last_mow_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda d: _local(d.last_mow_start),
    ),
    RobotSensor(
        key="last_mow_end",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda d: _local(d.last_mow_end),
    ),
    RobotSensor(
        key="last_error",
        device_class=SensorDeviceClass.ENUM,
        options=[*ERRORS.values(), STATE_UNKNOWN_CODE],
        value=lambda d: d.last_error,
    ),
    RobotSensor(
        key="last_error_at",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda d: _local(d.last_error_at),
    ),
    RobotSensor(
        key="voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.voltage,
    ),
    RobotSensor(
        key="work_hours",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.work_hours,
    ),
    RobotSensor(
        key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda d: d.firmware,
    ),
)


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(RobotSensorEntity(entry, d) for d in SENSORS)


class RobotSensorEntity(RobotEntity, SensorEntity):
    entity_description: RobotSensor

    def __init__(self, entry, description: RobotSensor) -> None:
        super().__init__(entry, description.key)
        self.entity_description = description

    @property
    def native_value(self):
        return self.entity_description.value(self._client.data)

    @property
    def extra_state_attributes(self):
        code = self._client.data.last_error_code
        if self.entity_description.key != "last_error" or code is None:
            return None
        return {"code": f"{code:02x}"}  # useful when the code is not known
