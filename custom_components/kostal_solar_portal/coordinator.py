"""Data update coordinator for the KOSTAL Solar Portal integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import KostalPortalApi, KostalPortalAuthError, KostalPortalError
from .const import CONF_BILLING_START, DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

DAILY_ENERGY_KEYS: tuple[str, ...] = (
    "total_yield",
    "feed_in_yield",
    "self_consumption_yield",
    "total_consumption_yield",
    "grid_consumption_yield",
    "battery_consumption_yield",
    "pv_consumption_yield",
)


@dataclass
class DeviceData:
    """Values of one inverter."""

    battery_soc: float | None = None
    last_contact: datetime | None = None


@dataclass
class PlantData:
    """Values of one plant."""

    info: dict[str, Any]
    status: str | None = None
    energy_today: dict[str, float] = field(default_factory=dict)
    power: dict[str, float] = field(default_factory=dict)
    power_timestamp: datetime | None = None
    yield_month: float | None = None
    yield_year: float | None = None
    # Energy totals (Wh) of the current month / year, same keys as energy_today.
    energy_month: dict[str, float] = field(default_factory=dict)
    energy_year: dict[str, float] = field(default_factory=dict)
    # Energy totals (Wh) since the start of the current billing period.
    energy_billing: dict[str, float] = field(default_factory=dict)
    # Energy totals (Wh) of completed periods: yesterday, last month, last year.
    energy_yesterday: dict[str, float] = field(default_factory=dict)
    energy_last_month: dict[str, float] = field(default_factory=dict)
    energy_last_year: dict[str, float] = field(default_factory=dict)
    # The same day / month one year before, for comparison.
    energy_yesterday_prev_year: dict[str, float] = field(default_factory=dict)
    energy_last_month_prev_year: dict[str, float] = field(default_factory=dict)
    billing_start: date | None = None
    devices: dict[int, DeviceData] = field(default_factory=dict)


type KostalConfigEntry = ConfigEntry[KostalCoordinator]


def _latest(series: list[dict[str, Any]] | None) -> tuple[float | None, str | None]:
    """Return value and timestamp of the newest non-null point."""
    for point in reversed(series or []):
        if point.get("value") is not None:
            return float(point["value"]), point.get("timestamp")
    return None, None


def _same_day_last_year(day: date) -> date:
    """The same calendar day one year before (28 February for a 29 February)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def billing_period_start(configured: str | None, today: date) -> date:
    """Start of the current billing period: the latest anniversary of the
    configured date that is not in the future (1 January if none is set)."""
    try:
        base = date.fromisoformat(configured) if configured else date(today.year, 1, 1)
    except ValueError:
        base = date(today.year, 1, 1)
    day = min(base.day, 28) if base.month == 2 else base.day
    start = date(today.year, base.month, day)
    if start > today:
        start = date(today.year - 1, base.month, day)
    return start


def _parse_ts(value: str | None, tz: tzinfo) -> datetime | None:
    if not value:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed


class KostalCoordinator(DataUpdateCoordinator[dict[int, PlantData]]):
    """Fetches all plants of the account."""

    config_entry: KostalConfigEntry

    def __init__(self, hass: HomeAssistant, entry: KostalConfigEntry, api: KostalPortalApi) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.api = api
        self._plants: dict[int, dict[str, Any]] = {}
        self._device_ids: dict[int, list[int]] = {}
        # Time of the first failed refresh in a row, None while refreshes work.
        self.failing_since: datetime | None = None
        # Completed periods change only once a day: plant id -> (day, values).
        self._past: dict[int, tuple[date, dict[str, dict[str, float]]]] = {}

    def newest_data(self) -> datetime | None:
        """Newest timestamp the portal reported (inverter contact or 10-min slot)."""
        stamps: list[datetime] = []
        for plant in (self.data or {}).values():
            if plant.power_timestamp:
                stamps.append(plant.power_timestamp)
            stamps.extend(d.last_contact for d in plant.devices.values() if d.last_contact)
        return max(stamps) if stamps else None

    def problem_since(self, max_age: timedelta) -> datetime | None:
        """Return since when there is a data problem, or None if data is fine.

        A problem is either a failing refresh (portal / sign-in not reachable)
        or data that is older than ``max_age``.
        """
        if self.failing_since is not None:
            return self.failing_since
        newest = self.newest_data()
        if newest is None:
            return None
        if dt_util.utcnow() - newest > max_age:
            return newest
        return None

    async def _async_update_data(self) -> dict[int, PlantData]:
        try:
            data = await self._async_fetch_all()
        except Exception:
            if self.failing_since is None:
                self.failing_since = dt_util.utcnow()
            raise
        self.failing_since = None
        return data

    async def _async_fetch_all(self) -> dict[int, PlantData]:
        try:
            if not self._plants:
                plants = await self.api.async_get_plants()
                self._plants = {int(p["id"]): p for p in plants}
                self._device_ids = await self.api.async_get_device_ids()
            result: dict[int, PlantData] = {}
            for plant_id, info in self._plants.items():
                result[plant_id] = await self._fetch_plant(plant_id, info)
            return result
        except KostalPortalAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (KostalPortalError, asyncio.TimeoutError) as err:
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001 - network layer errors
            raise UpdateFailed(f"Unexpected error: {err}") from err

    async def _past_periods(self, plant_id: int, today: date) -> dict[str, dict[str, float]]:
        """Energy (Wh) of completed periods and of the same periods a year before.

        Keys: yesterday, yesterday_prev_year, last_year, last_month_prev_year and
        (needed in January only) last_month_from_last_year. Fetched once a day;
        a failure only leaves these values unknown and is retried next refresh.
        """
        cached = self._past.get(plant_id)
        if cached and cached[0] == today:
            return cached[1]
        api = self.api
        failed: list[str] = []

        async def _safe(kind: str, start: date, end: date, resolution: str) -> dict[str, list[dict[str, Any]]]:
            try:
                return await api.async_get_chart(plant_id, kind, start, end, resolution)
            except KostalPortalError as err:
                _LOGGER.debug("%s %s-%s not available: %s", kind, start, end, err)
                failed.append(kind)
                return {}

        async def _pair(start: date, end: date, resolution: str) -> tuple[dict, dict]:
            return await asyncio.gather(
                _safe("generation", start, end, resolution),
                _safe("home-consumption", start, end, resolution),
            )

        def _day(pair: tuple[dict, dict]) -> dict[str, float]:
            result: dict[str, float] = {}
            for series in pair:
                for key, points in series.items():
                    value, _ = _latest(points)
                    if value is not None:
                        result[key] = value
            if result:
                for key in DAILY_ENERGY_KEYS:
                    result.setdefault(key, 0.0)
            return result

        def _months(pair: tuple[dict, dict], prefix: str | None) -> dict[str, float]:
            """Sum of all months, or only the month whose timestamp starts with prefix."""
            result: dict[str, float] = {}
            for series in pair:
                for key, points in series.items():
                    values = [
                        float(p.get("value") or 0)
                        for p in points or []
                        if prefix is None or str(p.get("timestamp", "")).startswith(prefix)
                    ]
                    if values:
                        result[key] = sum(values)
            return result

        yesterday = today - timedelta(days=1)
        last_month = today.replace(day=1) - timedelta(days=1)  # any day of last month
        prev_year_month = date(last_month.year - 1, last_month.month, 1)
        prev_year_prefix = prev_year_month.strftime("%Y-%m")

        day, day_prev, last_year = await asyncio.gather(
            _pair(yesterday, yesterday, "DAY"),
            _pair(_same_day_last_year(yesterday), _same_day_last_year(yesterday), "DAY"),
            _pair(date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), "MONTH"),
        )
        if prev_year_month.year == today.year - 1:
            month_prev = _months(last_year, prev_year_prefix)
        else:  # January: last month is December of last year, compare with the year before
            month_prev = _months(
                await _pair(prev_year_month, date(prev_year_month.year, 12, 31), "MONTH"),
                prev_year_prefix,
            )
        result = {
            "yesterday": _day(day),
            "yesterday_prev_year": _day(day_prev),
            "last_year": _months(last_year, None),
            "last_month_prev_year": month_prev,
            "last_month_from_last_year": _months(last_year, last_month.strftime("%Y-%m")),
        }
        if not failed:
            self._past[plant_id] = (today, result)
        return result

    async def _fetch_plant(self, plant_id: int, info: dict[str, Any]) -> PlantData:
        # Zeitzonen-Datenbank kann Dateien lesen: nicht im Event-Loop laden
        name = info.get("timezone")
        tz = (await dt_util.async_get_time_zone(name) if name else None) or dt_util.get_default_time_zone()
        today = datetime.now(tz).date()
        api = self.api
        data = PlantData(info=info)

        year_start, year_end = today.replace(month=1, day=1), today.replace(month=12, day=31)

        async def _optional(kind: str) -> dict[str, list[dict[str, Any]]]:
            """Monthly series for the cost sensors; a failure must not break the rest."""
            try:
                return await api.async_get_chart(plant_id, kind, year_start, year_end, "MONTH")
            except KostalPortalError as err:
                _LOGGER.debug("Monthly %s not available: %s", kind, err)
                return {}

        billing_start = billing_period_start(
            self.config_entry.options.get(CONF_BILLING_START), today
        )
        data.billing_start = billing_start

        async def _billing(kind: str) -> dict[str, list[dict[str, Any]]]:
            try:
                return await api.async_get_chart(plant_id, kind, billing_start, today, "DAY")
            except KostalPortalError as err:
                _LOGGER.debug("Daily %s for billing period not available: %s", kind, err)
                return {}

        gen_months, cons_months, gen_days, cons_days = await asyncio.gather(
            _optional("generation"), _optional("home-consumption"),
            _billing("generation"), _billing("home-consumption"),
        )
        for series in (gen_days, cons_days):
            for key, points in series.items():
                data.energy_billing[key] = sum(float(p.get("value") or 0) for p in points or [])
        prefix = today.strftime("%Y-%m")
        last_month_prefix = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        for series in (gen_months, cons_months):
            for key, points in series.items():
                total = 0.0
                for point in points or []:
                    value = float(point.get("value") or 0)
                    total += value
                    stamp = str(point.get("timestamp", ""))
                    if stamp.startswith(prefix):
                        data.energy_month[key] = value
                    elif stamp.startswith(last_month_prefix):
                        data.energy_last_month[key] = value
                data.energy_year[key] = total

        past = await self._past_periods(plant_id, today)
        data.energy_yesterday = past["yesterday"]
        data.energy_yesterday_prev_year = past["yesterday_prev_year"]
        data.energy_last_year = past["last_year"]
        data.energy_last_month_prev_year = past["last_month_prev_year"]
        if today.month == 1:
            data.energy_last_month = past["last_month_from_last_year"]

        status, generation, consumption, power, months = await asyncio.gather(
            api.async_get_status(plant_id),
            api.async_get_chart(plant_id, "generation", today, today, "DAY"),
            api.async_get_chart(plant_id, "home-consumption", today, today, "DAY"),
            # From yesterday on, so there is a latest value right after midnight too.
            api.async_get_chart(
                plant_id, "power", today - timedelta(days=1), today, "TEN_MINUTES"
            ),
            api.async_get_chart(
                plant_id, "total-yield", today.replace(month=1, day=1),
                today.replace(month=12, day=31), "MONTH",
            ),
        )

        data.status = status.get("status")
        timestamps = status.get("deviceTimestamps") or {}

        for series in (generation, consumption):
            for key, points in series.items():
                value, _ = _latest(points)
                if value is not None:
                    data.energy_today[key] = value
        # Before the first values of a day arrive the portal returns empty
        # series: the daily totals are 0 then, not unknown.
        for key in DAILY_ENERGY_KEYS:
            data.energy_today.setdefault(key, 0.0)

        newest: str | None = None
        for key, points in power.items():
            value, ts = _latest(points)
            if value is not None:
                data.power[key] = value
                if ts and (newest is None or ts > newest):
                    newest = ts
        data.power_timestamp = _parse_ts(newest, tz)

        # The portal has no daily battery charge energy; derive it from the
        # 10-minute average charging power (W * 1/6 h = Wh).
        day = today.isoformat()
        data.energy_today["battery_charge_yield"] = sum(
            float(p.get("value") or 0) / 6
            for p in power.get("battery_charge_power") or []
            if str(p.get("timestamp", "")).startswith(day)
        )

        month_points = months.get("total_yield") or []
        if month_points:
            data.yield_year = sum(float(p.get("value") or 0) for p in month_points)
            prefix = today.strftime("%Y-%m")
            for point in month_points:
                if str(point.get("timestamp", "")).startswith(prefix):
                    data.yield_month = float(point.get("value") or 0)

        device_ids = set(self._device_ids.get(plant_id, [])) | {int(d) for d in timestamps}
        for device_id in sorted(device_ids):
            device = DeviceData(last_contact=_parse_ts(timestamps.get(str(device_id)), tz))
            try:
                soc = await api.async_get_device_chart(
                    plant_id, device_id, "battery-soc", today, today, "TEN_MINUTES"
                )
                device.battery_soc, _ = _latest(soc.get("state_of_charge"))
            except KostalPortalError as err:
                _LOGGER.debug("No battery data for device %s: %s", device_id, err)
            data.devices[device_id] = device

        return data
