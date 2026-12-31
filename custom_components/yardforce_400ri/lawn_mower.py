"""Lawn mower: Start, Stop and Home."""

from __future__ import annotations

from homeassistant.components.lawn_mower import (
    LawnMowerActivity, LawnMowerEntity, LawnMowerEntityFeature,
)

from .entity import RobotEntity
from .protocol import HOME, STOP

ACTIVITY = {
    "running": LawnMowerActivity.MOWING,
    "cutting": LawnMowerActivity.MOWING,
    "instant_mowing": LawnMowerActivity.MOWING,
    "returning_home": LawnMowerActivity.RETURNING,
    "low_battery": LawnMowerActivity.RETURNING,
    "waiting": LawnMowerActivity.PAUSED,
    "close_cover": LawnMowerActivity.PAUSED,
    "standby": LawnMowerActivity.PAUSED,
    "pause_mode": LawnMowerActivity.PAUSED,
    "spare_time": LawnMowerActivity.DOCKED,
    "charging": LawnMowerActivity.DOCKED,
}


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([RobotMower(entry, "mower")])


class RobotMower(RobotEntity, LawnMowerEntity):
    _attr_name = None
    _attr_supported_features = (
        LawnMowerEntityFeature.START_MOWING
        | LawnMowerEntityFeature.PAUSE
        | LawnMowerEntityFeature.DOCK
    )

    @property
    def activity(self) -> LawnMowerActivity | None:
        state = self._client.data.state
        if state in (None, "unknown_code"):
            return None
        return ACTIVITY.get(state, LawnMowerActivity.ERROR)

    async def async_start_mowing(self) -> None:
        await self._run(self._client.start())

    async def async_pause(self) -> None:
        await self._run(self._client.finish(STOP))

    async def async_dock(self) -> None:
        await self._run(self._client.finish(HOME))
