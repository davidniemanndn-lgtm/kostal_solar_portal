# KOSTAL Solar Portal for Home Assistant (unofficial)

Custom integration that reads the data of your PV plant from the
**KOSTAL Solar Portal** (kostal-solar-portal.com) – the cloud portal behind the
KOSTAL Solar Terminal. Useful when you cannot reach your inverter locally
(for local access use the official
[Kostal Plenticore](https://www.home-assistant.io/integrations/kostal_plenticore/) integration).

> **Not affiliated with or endorsed by KOSTAL Solar Electric GmbH.**
> The integration uses the same undocumented web API as the portal itself.
> It may stop working whenever KOSTAL changes the portal.
> Please respect the portal's terms of use: the data is for your own evaluation only.

## Features

Per plant:

| Sensor | Notes |
|---|---|
| Yield today, grid feed-in today, self-consumed PV today | energy (kWh), usable in the Energy dashboard |
| Home consumption today, from grid / battery / PV today | energy (kWh) |
| Battery charge today | energy (kWh), derived from the 10-minute charging power |
| Yield this month, yield this year | energy (kWh) |
| Power values (PV, battery charge/discharge, grid, home …) | latest 10-minute average (W) |
| Electricity cost today / this month / this year | from your own prices, see below |
| Electricity cost of the billing period (since …) | the billing period starts on a configurable date and repeats yearly |
| Electricity cost yesterday / last month / last year | completed periods |
| Electricity cost yesterday / last month (previous year) | the same day / month one year before, for comparison |
| Data problem | binary sensor: portal not reachable or data older than 30 minutes |
| Status, last data | diagnostic |

Per inverter: battery state of charge, last contact.

## Outage notice

If no current data arrives for longer than the delay, a repair issue appears
under **Settings → Repairs**. It names the plant and the time since when data
is missing, and it disappears on its own as soon as data arrives again.

- On by default, also for existing entries.
- Turn it off or change the delay under **Configure → Notifications**.
- Default delay: 120 minutes, because the portal delivers data with a delay.
- For automations, use the **Data problem** binary sensor.

## Prices and costs

The costs are calculated with **your own prices** (options of the integration, in ct/kWh),
not with the prices stored in the portal:

* electricity from the grid,
* own PV / battery electricity (e.g. if you pay a landlord or a tenant electricity model),
* feed-in tariff (subtracted).

Change them under *Settings → Devices & services → KOSTAL Solar Portal → Configure*;
all cost sensors follow immediately. The start date of the billing period is set there too.

The portal only stores **10-minute averages**, which arrive with a few minutes of delay.
The integration polls every 5 minutes. It is fine for statistics and the Energy
dashboard, not for fast control loops (e.g. PV surplus charging).

## Installation

### HACS

Search for **KOSTAL Solar Portal** in HACS and install it. Until the integration is listed in the HACS default store, add this repository as a custom repository first (HACS → ⋮ → Custom repositories, type *Integration*).

Install **KOSTAL Solar Portal (unofficial)** and restart Home Assistant.

### Manual

Copy `custom_components/kostal_solar_portal` into your `config/custom_components`
folder and restart Home Assistant.

## Setup

*Settings → Devices & services → Add integration → KOSTAL Solar Portal* and sign in
with the e-mail address and password of your KOSTAL Solar Terminal account.

The password is stored in Home Assistant, because the portal (Azure AD B2C, browser
app) only issues refresh tokens that expire after about 24 hours; the integration
signs in again automatically when that happens.

## How it works

* Sign-in: Azure AD B2C authorization code flow with PKCE, the same flow the portal's
  web app uses (client id and authority from the portal's public `env.js`).
* Data: `GET /api/plants`, `/api/plants/{id}/status`,
  `/api/chart-data/{id}/generation|home-consumption|power|total-yield`,
  `/api/chart-data/{id}/devices/{device}/battery-soc`.

## Icon

The integration ships its own neutral icon (sun above a solar panel). The KOSTAL logo is a
trademark of KOSTAL Solar Electric GmbH and is not included. You can replace the icon locally
with your own as `custom_components/kostal_solar_portal/brand/icon.png` (256×256 px) and
`icon@2x.png` (512×512 px).

## Versioning

Versions follow the scheme `YEAR.MONTH.PATCH`, e.g. `2026.12.0`.

## License

[MIT](LICENSE)
