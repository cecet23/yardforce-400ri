"""Safety switch for starting the mower, and settings stored in the mower."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory

from .entity import RobotEntity
from .protocol import GET_EDGE, GET_RAIN


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities(
        [
            StartAllowed(entry, "start_allowed"),
            Setting(entry, "rain_sensor", GET_RAIN),
            Setting(entry, "edge_cut", GET_EDGE),
        ]
    )


class StartAllowed(RobotEntity, SwitchEntity):
    """Valid for one start only: turns itself off, also at every restart."""

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._client.start_allowed

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._client.start_allowed = True

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._client.start_allowed = False


class Setting(RobotEntity, SwitchEntity):
    """Setting stored in the mower. Unavailable until the mower tells its value."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry, key: str, code: int) -> None:
        super().__init__(entry, key)
        self._key, self._code = key, code

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        return getattr(self._client.data, self._key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._run(self._client.change_setting(self._code, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._run(self._client.change_setting(self._code, False))
