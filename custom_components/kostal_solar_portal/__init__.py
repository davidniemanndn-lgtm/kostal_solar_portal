"""KOSTAL Solar Portal integration (unofficial)."""

from __future__ import annotations

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import KostalPortalApi, new_cookie_jar
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, ISSUE_AFTER
from .coordinator import KostalConfigEntry, KostalCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: KostalConfigEntry) -> bool:
    """Set up KOSTAL Solar Portal from a config entry."""
    # Own session with its own cookie jar for the B2C sign-in.
    session = async_create_clientsession(hass, cookie_jar=new_cookie_jar())
    api = KostalPortalApi(session, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
    coordinator = KostalCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    issue_id = f"no_data_{entry.entry_id}"

    @callback
    def _check_issue(*_: object) -> None:
        """Raise a repair issue when data is missing for longer than ISSUE_AFTER."""
        since = coordinator.problem_since(ISSUE_AFTER)
        if since is None:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            return
        if dt_util.utcnow() - since < ISSUE_AFTER and coordinator.failing_since is not None:
            return  # failing, but not long enough yet
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="no_data",
            translation_placeholders={
                "title": entry.title,
                "since": dt_util.as_local(since).strftime("%d.%m.%Y %H:%M"),
            },
        )

    async def _options_updated(hass: HomeAssistant, entry: KostalConfigEntry) -> None:
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_options_updated))
    entry.async_on_unload(coordinator.async_add_listener(_check_issue))
    entry.async_on_unload(async_track_time_interval(hass, _check_issue, DEFAULT_SCAN_INTERVAL))
    _check_issue()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KostalConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: KostalConfigEntry) -> None:
    """Clean up the repair issue when the entry is removed."""
    ir.async_delete_issue(hass, DOMAIN, f"no_data_{entry.entry_id}")
