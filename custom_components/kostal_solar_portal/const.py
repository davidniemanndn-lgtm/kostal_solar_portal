"""Constants for the KOSTAL Solar Portal integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "kostal_solar_portal"

# Azure AD B2C settings used by the KOSTAL Solar Portal web app
# (taken from https://kostal-solar-portal.com/assets/environment/env.js).
B2C_HOST: Final = "https://b2ckostal.b2clogin.com"
B2C_AUTHORITY: Final = f"{B2C_HOST}/b2ckostal.onmicrosoft.com/B2C_1a_SignIn"
B2C_AUTHORIZE_URL: Final = f"{B2C_AUTHORITY}/oauth2/v2.0/authorize"
B2C_TOKEN_URL: Final = f"{B2C_AUTHORITY}/oauth2/v2.0/token"
CLIENT_ID: Final = "4db04ad0-3096-4b89-9e88-ac5c1a090014"
PORTAL_ORIGIN: Final = "https://kostal-solar-portal.com"
REDIRECT_URI: Final = f"{PORTAL_ORIGIN}/plants"
SCOPE: Final = (
    "https://b2ckostal.onmicrosoft.com/kostal-solar-portal/Portal.User.Ui "
    "openid profile offline_access"
)
API_BASE: Final = f"{PORTAL_ORIGIN}/api"

# The portal stores 10-minute averages, so polling more often makes no sense.
DEFAULT_SCAN_INTERVAL: Final = timedelta(minutes=5)

# Options: prices per kWh. Entered in cent (ct/kWh) since version 0.2;
# older entries stored euro and have no CONF_PRICE_UNIT.
CONF_PRICE_GRID: Final = "price_grid"
CONF_PRICE_OWN: Final = "price_own"
CONF_PRICE_FEED_IN: Final = "price_feed_in"
CONF_PRICE_UNIT: Final = "price_unit"
PRICE_UNIT_CENT: Final = "ct"
DEFAULT_PRICE_GRID: Final = 30.0  # ct/kWh
DEFAULT_PRICE_OWN: Final = 0.0
DEFAULT_PRICE_FEED_IN: Final = 0.0


def price_in_euro(options: dict, key: str, default_ct: float) -> float:
    """Price per kWh in euro from the options (handles the old euro format)."""
    if key not in options:
        return default_ct / 100
    value = float(options[key])
    return value / 100 if options.get(CONF_PRICE_UNIT) == PRICE_UNIT_CENT else value


def price_in_cent(options: dict, key: str, default_ct: float) -> float:
    """Price per kWh in cent for the options form."""
    return round(price_in_euro(options, key, default_ct) * 100, 3)
# Start of the billing period (date, YYYY-MM-DD); repeats every year.
CONF_BILLING_START: Final = "billing_start"

# Data older than this counts as a problem (binary sensor "data problem").
STALE_AFTER: Final = timedelta(minutes=30)
# Outage notice (repair issue), on by default; see the shared outage standard.
CONF_OUTAGE_ISSUE: Final = "outage_issue"
CONF_OUTAGE_MINUTES: Final = "outage_minutes"
DEFAULT_OUTAGE_MINUTES: Final = 120  # cloud data arrives with a delay
SECTION_NOTIFICATIONS: Final = "notifications"

USER_AGENT: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
