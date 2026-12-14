"""Config flow for the KOSTAL Solar Portal integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.data_entry_flow import section
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import KostalPortalApi, KostalPortalAuthError, KostalPortalError, new_cookie_jar
from .const import (
    CONF_BILLING_START,
    CONF_OUTAGE_ISSUE,
    CONF_OUTAGE_MINUTES,
    CONF_PRICE_FEED_IN,
    CONF_PRICE_GRID,
    CONF_PRICE_OWN,
    DEFAULT_OUTAGE_MINUTES,
    DEFAULT_PRICE_FEED_IN,
    DEFAULT_PRICE_GRID,
    DEFAULT_PRICE_OWN,
    CONF_PRICE_UNIT,
    DOMAIN,
    PRICE_UNIT_CENT,
    SECTION_NOTIFICATIONS,
    price_in_cent,
)

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)


PRICE_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=0, max=500, step=0.01, mode=NumberSelectorMode.BOX,
                         unit_of_measurement="ct/kWh")
)

OUTAGE_MINUTES_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=5, max=1440, step=5, mode=NumberSelectorMode.BOX, unit_of_measurement="min")
)


class KostalOptionsFlow(OptionsFlow):
    """Prices for the cost sensors and the outage notice."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = dict(user_input)
            data.update(data.pop(SECTION_NOTIFICATIONS, {}))
            data[CONF_PRICE_UNIT] = PRICE_UNIT_CENT
            return self.async_create_entry(data=data)
        opts = dict(self.config_entry.options)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PRICE_GRID, default=price_in_cent(opts, CONF_PRICE_GRID, DEFAULT_PRICE_GRID)
                ): PRICE_SELECTOR,
                vol.Required(
                    CONF_PRICE_OWN, default=price_in_cent(opts, CONF_PRICE_OWN, DEFAULT_PRICE_OWN)
                ): PRICE_SELECTOR,
                vol.Required(
                    CONF_PRICE_FEED_IN,
                    default=price_in_cent(opts, CONF_PRICE_FEED_IN, DEFAULT_PRICE_FEED_IN),
                ): PRICE_SELECTOR,
                vol.Optional(
                    CONF_BILLING_START,
                    description={"suggested_value": opts.get(CONF_BILLING_START)},
                ): DateSelector(),
                vol.Required(SECTION_NOTIFICATIONS): section(
                    vol.Schema(
                        {
                            vol.Required(
                                CONF_OUTAGE_ISSUE, default=bool(opts.get(CONF_OUTAGE_ISSUE, True))
                            ): BooleanSelector(),
                            vol.Required(
                                CONF_OUTAGE_MINUTES,
                                default=opts.get(CONF_OUTAGE_MINUTES, DEFAULT_OUTAGE_MINUTES),
                            ): OUTAGE_MINUTES_SELECTOR,
                        }
                    ),
                    {"collapsed": False},
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


class KostalSolarPortalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> KostalOptionsFlow:
        return KostalOptionsFlow()

    async def _validate(self, email: str, password: str) -> tuple[str | None, list[dict[str, Any]]]:
        """Try to sign in. Returns (error key, plants)."""
        # HA closes this session on shutdown; it must not be closed here.
        session = async_create_clientsession(self.hass, cookie_jar=new_cookie_jar())
        api = KostalPortalApi(session, email, password)
        try:
            await api.async_login()
            plants = await api.async_get_plants()
        except KostalPortalAuthError:
            return "invalid_auth", []
        except KostalPortalError as err:
            _LOGGER.warning("Could not connect to KOSTAL Solar Portal: %s", err)
            return "cannot_connect", []
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error during sign-in")
            return "unknown", []
        if not plants:
            return "no_plants", []
        return None, plants

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            await self.async_set_unique_id(email.lower())
            self._abort_if_unique_id_configured()
            error, plants = await self._validate(email, user_input[CONF_PASSWORD])
            if error is None:
                # Plant name instead of the e-mail address: titles show up in
                # the UI, notices and logs.
                name = next((p["name"] for p in plants if p.get("name")), None)
                return self.async_create_entry(
                    title=f"KOSTAL Solar Portal ({name})" if name else "KOSTAL Solar Portal",
                    data={CONF_EMAIL: email, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )
            errors["base"] = error
        return self.async_show_form(step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            error, _ = await self._validate(entry.data[CONF_EMAIL], user_input[CONF_PASSWORD])
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
