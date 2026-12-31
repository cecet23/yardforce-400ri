"""Yard Force 400Ri."""

from __future__ import annotations

from homeassistant.components import network
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .client import LoginRefused, RobotClient
from .const import (
    CONF_ADDRESS, CONF_CONNECTION, CONF_LOGIN, CONF_RELAY, CONF_ROBOT_ID, DOMAIN, LOCAL,
)
from .local import LocalClient
from .protocol import parse_login, parse_robot_id

PLATFORMS = [
    Platform.BINARY_SENSOR, Platform.LAWN_MOWER, Platform.NUMBER, Platform.SENSOR,
    Platform.SWITCH,
]

type RobotEntry = ConfigEntry[RobotClient]


async def async_setup_entry(hass: HomeAssistant, entry: RobotEntry) -> bool:
    store: Store[dict[str, str | None]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    saved = (await store.async_load() or {}).get("until")

    async def save(until) -> None:
        await store.async_save({"until": until.isoformat() if until else None})

    issue_id = f"window_not_cleared_{entry.entry_id}"

    def warn(problem: bool) -> None:
        if not problem:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="window_not_cleared",
        )

    robot_id = parse_robot_id(entry.data[CONF_ROBOT_ID])
    shared = {
        "now": dt_util.now,
        "save": save,
        "warn": warn,
        "until": dt_util.parse_datetime(saved) if saved else None,
    }
    if entry.options.get(CONF_CONNECTION) == LOCAL:
        address = entry.options.get(CONF_ADDRESS)
        if not address:
            address = await network.async_get_source_ip(hass)
        client = LocalClient(
            robot_id, address, entry.options.get(CONF_RELAY, True), **shared
        )
    elif CONF_LOGIN not in entry.data:
        raise ConfigEntryError("The access code is needed to use the cloud")
    else:
        client = RobotClient(
            entry.data[CONF_HOST],
            entry.data[CONF_PORT],
            robot_id,
            parse_login(entry.data[CONF_LOGIN]),
            **shared,
        )
    try:
        await client.connect()
    except LoginRefused as err:
        raise ConfigEntryError("The server refused the access code") from err
    except (OSError, TimeoutError) as err:
        raise ConfigEntryNotReady(f"Connection failed: {err}") from err

    entry.runtime_data = client
    entry.async_on_unload(client.close)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, client.run(), "yardforce_400ri")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RobotEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
