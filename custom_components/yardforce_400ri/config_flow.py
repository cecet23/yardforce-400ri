"""Config flow."""

from __future__ import annotations

import asyncio
import ipaddress
from typing import Any

import voluptuous as vol

from homeassistant.components import network
from homeassistant.config_entries import (
    ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector, SelectSelectorConfig, TextSelector, TextSelectorConfig, TextSelectorType,
)

from .client import LoginRefused, RobotClient
from .const import (
    CLOUD, CONF_ADDRESS, CONF_CONNECTION, CONF_LOGIN, CONF_RELAY, CONF_ROBOT_ID,
    DEFAULT_HOST, DEFAULT_PORT, DOMAIN, LOCAL,
)
from .local import find_mower
from .protocol import parse_login, parse_robot_id


WAIT_FOR_MOWER = 600  # seconds


def _valid_address(text: str | None) -> bool:
    try:
        return not text or bool(ipaddress.IPv4Address(text))
    except ValueError:
        return False


class RobotConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}
        self._search: asyncio.Task[bytes] | None = None
        self._robot_id = b""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> RobotOptionsFlow:
        return RobotOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[LOCAL, CLOUD])

    async def async_step_local(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if _valid_address(user_input[CONF_ADDRESS]):
                self._options = {CONF_CONNECTION: LOCAL, **user_input}
                return await self.async_step_wait()
            errors[CONF_ADDRESS] = "invalid_address"
        address = await network.async_get_source_ip(self.hass)
        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS, default=address): str,
                vol.Required(CONF_RELAY, default=True): bool,
            }
        )
        return self.async_show_form(
            step_id=LOCAL,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def async_step_wait(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Listen until the mower shows up."""
        if self._search is None:
            known = {
                bytes.fromhex(entry.data[CONF_ROBOT_ID])
                for entry in self._async_current_entries()
            }
            self._search = self.hass.async_create_task(
                asyncio.wait_for(find_mower(known), WAIT_FOR_MOWER)
            )
        if not self._search.done():
            return self.async_show_progress(
                step_id="wait",
                progress_action="wait",
                progress_task=self._search,
                description_placeholders={"address": self._options[CONF_ADDRESS]},
            )
        search, self._search = self._search, None
        try:
            self._robot_id = search.result()
        except TimeoutError:
            return self.async_show_progress_done(next_step_id="not_found")
        except OSError:
            return self.async_show_progress_done(next_step_id="port_in_use")
        return self.async_show_progress_done(next_step_id="found")

    async def async_step_not_found(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self.async_step_wait()
        return self.async_show_form(step_id="not_found")

    async def async_step_port_in_use(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_abort(reason="port_in_use")

    async def async_step_found(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="found",
                description_placeholders={"robot_id": self._robot_id.hex(":")},
            )
        await self.async_set_unique_id(self._robot_id.hex(), raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Yard Force 400Ri",
            data={CONF_ROBOT_ID: self._robot_id.hex()},
            options=self._options,
        )

    @callback
    def async_remove(self) -> None:
        """Stop listening if the dialog is closed."""
        if self._search is not None:
            self._search.cancel()

    async def async_step_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            robot_id = login = None
            try:
                robot_id = parse_robot_id(user_input[CONF_ROBOT_ID])
            except ValueError:
                errors[CONF_ROBOT_ID] = "invalid_id"
            try:
                login = parse_login(user_input[CONF_LOGIN])
            except ValueError:
                errors[CONF_LOGIN] = "invalid_login"
            if robot_id and login:
                await self.async_set_unique_id(robot_id.hex(), raise_on_progress=False)
                self._abort_if_unique_id_configured()
                client = RobotClient(
                    user_input[CONF_HOST], user_input[CONF_PORT], robot_id, login
                )
                try:
                    await client.connect()
                except LoginRefused:
                    errors["base"] = "login_refused"
                except (OSError, TimeoutError):
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(
                        title="Yard Force 400Ri",
                        data={
                            CONF_HOST: user_input[CONF_HOST],
                            CONF_PORT: user_input[CONF_PORT],
                            CONF_ROBOT_ID: robot_id.hex(),
                            CONF_LOGIN: login.hex(),
                        },
                    )
                finally:
                    await client.close()

        schema = vol.Schema(
            {
                vol.Required(CONF_ROBOT_ID): str,
                vol.Required(CONF_LOGIN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Required(CONF_HOST, default=DEFAULT_HOST): str,
                vol.Required(CONF_PORT, default=DEFAULT_PORT): vol.All(
                    int, vol.Range(min=1, max=65535)
                ),
            }
        )
        return self.async_show_form(
            step_id=CLOUD,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )


class RobotOptionsFlow(OptionsFlowWithReload):
    """Choose between the cloud and the local server."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if not _valid_address(user_input.get(CONF_ADDRESS)):
                errors[CONF_ADDRESS] = "invalid_address"
            elif (
                user_input[CONF_CONNECTION] == CLOUD
                and CONF_LOGIN not in self.config_entry.data
            ):
                errors[CONF_CONNECTION] = "no_login"
            else:
                return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(CONF_CONNECTION, default=CLOUD): SelectSelector(
                    SelectSelectorConfig(
                        options=[CLOUD, LOCAL], translation_key=CONF_CONNECTION
                    )
                ),
                vol.Required(CONF_RELAY, default=True): bool,
                vol.Optional(CONF_ADDRESS): str,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
