"""Base entity."""

from __future__ import annotations

from collections.abc import Awaitable

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .client import ScheduleMismatch, SettingMismatch, StartNotAllowed, TooLate
from .const import DOMAIN


def _error(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


class RobotEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry, key: str) -> None:
        self._client = entry.runtime_data
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id)},
            name="Yard Force 400Ri",
            manufacturer="Yard Force",
            model="400Ri",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._client.add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self._client.available

    async def _run(self, action: Awaitable[None]) -> None:
        try:
            await action
        except StartNotAllowed as err:
            raise _error("start_not_allowed") from err
        except TooLate as err:
            raise _error("too_late") from err
        except ScheduleMismatch as err:
            raise _error("schedule_mismatch") from err
        except SettingMismatch as err:
            raise _error("setting_mismatch") from err
        except TimeoutError as err:
            raise _error("not_confirmed") from err
        except OSError as err:
            raise _error("not_connected") from err
