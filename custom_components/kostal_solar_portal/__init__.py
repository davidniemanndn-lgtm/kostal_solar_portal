"""KOSTAL Solar Portal integration (unofficial)."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .api import KostalPortalApi, new_cookie_jar
from .const import (
    CONF_OUTAGE_ISSUE,
    CONF_OUTAGE_MINUTES,
    DEFAULT_OUTAGE_MINUTES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .coordinator import KostalConfigEntry, KostalCoordinator

README_URL = "https://github.com/davidniemanndn-lgtm/kostal_solar_portal#outage-notice"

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

    issue_id = f"outage_{entry.entry_id}"
    # Former id of the same notice (before the shared outage standard)
    ir.async_delete_issue(hass, DOMAIN, f"no_data_{entry.entry_id}")
    enabled = bool(entry.options.get(CONF_OUTAGE_ISSUE, True))
    try:
        minutes = max(1.0, float(entry.options.get(CONF_OUTAGE_MINUTES, DEFAULT_OUTAGE_MINUTES)))
    except (TypeError, ValueError):
        minutes = float(DEFAULT_OUTAGE_MINUTES)
    issue_after = timedelta(minutes=minutes)

    @callback
    def _check_issue(*_: object) -> None:
        """Raise a repair issue when data is missing for longer than the configured delay."""
        since = coordinator.problem_since(issue_after)
        if not enabled or since is None:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            return
        if dt_util.utcnow() - since < issue_after and coordinator.failing_since is not None:
            return  # failing, but not long enough yet
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            learn_more_url=README_URL,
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
    ir.async_delete_issue(hass, DOMAIN, f"outage_{entry.entry_id}")
    ir.async_delete_issue(hass, DOMAIN, f"no_data_{entry.entry_id}")
