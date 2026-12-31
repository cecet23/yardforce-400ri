"""Mowing time, restored after a restart."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.number import NumberDeviceClass, NumberMode, RestoreNumber
from homeassistant.const import UnitOfTime

from .entity import RobotEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([MowingTime(entry, "mowing_time")])


class MowingTime(RobotEntity, RestoreNumber):
    _attr_device_class = NumberDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_native_min_value = 1
    _attr_native_max_value = 10
    _attr_native_step = 0.5
    _attr_mode = NumberMode.SLIDER

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> float:
        return self._client.mowing_time / timedelta(hours=1)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value and 1 <= last.native_value <= 10:
            self._client.mowing_time = timedelta(hours=last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        """Applies from the next start."""
        self._client.mowing_time = timedelta(hours=value)
        self.async_write_ha_state()
