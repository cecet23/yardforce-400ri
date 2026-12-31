"""Binary sensors: charging, mowing window."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass, BinarySensorEntity,
)

from .entity import RobotEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        [RobotCharging(entry, "charging"), RobotWindow(entry, "window")]
    )


class RobotCharging(RobotEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    @property
    def is_on(self) -> bool | None:
        return self._client.data.charging


class RobotWindow(RobotEntity, BinarySensorEntity):
    """On while the window written by Start is stored in the mower."""

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._client.until is not None

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        until = self._client.until
        return {"until": until.isoformat() if until else None}
