"""Constants of the Eni Plenitude integration."""

from __future__ import annotations

import hashlib
from datetime import timedelta

DOMAIN = "plenitude"
VERSION = "0.7.0"

# Cards (frontend/plenitude-cards.js), served by the integration and loaded by the frontend.
CARDS_URL = "/plenitude_static"
CARDS_FILE = "plenitude-cards.js"

CONF_SUPPLY = "supply"  # key of the supply: hash of the POD (PDR for gas), never the code itself
# Commodity of the entry. The entries made before gas was supported have no commodity: they are electricity.
CONF_COMMODITY = "commodity"
COMMODITY_POWER = "luce"
COMMODITY_GAS = "gas"

# The Gigya session lasts what the login asks for: 30 days were granted on 2026-11-22.
SESSION_EXPIRATION = 30 * 24 * 3600
# Minimum time between two logins with the password: when the customer area refuses the data of a new login,
# Home Assistant retries the setup every 80 seconds, and a login each time would only multiply the sessions.
LOGIN_PAUSE = timedelta(minutes=15)

# Data arrive about two days late, once a day: a few checks a day are enough.
UPDATE_INTERVAL = timedelta(hours=6)
# Days without data, or with only some of their hours, in this window are asked again (once a day), in case they
# arrive late; the estimated categories that came after the hours are read again too.
RECHECK_DAYS = 14
# First import: walk back until this many consecutive days without data, at most HISTORY_MAX_DAYS.
HISTORY_EMPTY_RUN = 31
HISTORY_MAX_DAYS = 3 * 366
# First import: days asked three at a time, with a pause after each round, to be gentle with the portal. Measured
# on 2026-11-23, same session, rounds interleaved: 15 days in 15 s one at a time, in 5-6 s three at a time, with
# the same answers and no errors.
HISTORY_WORKERS = 3
REQUEST_PAUSE = 0.4
# First import: the most recent days are written as soon as they are read, so that sensors and cards show
# something in seconds; the whole history follows (minutes for years of data) and rewrites them.
FIRST_RESULTS_DAYS = 14

STORAGE_VERSION = 1

# Event fired when a sync brings newer data: a new last day (electricity) or a new last month (gas). Not on the first
# import, nor again after a restart: the last data announced is kept in the storage of the entry.
EVENT_NEW_DATA = f"{DOMAIN}_new_data"

# Statistic keys, appended to the prefix of the supply.
STAT_ENERGY = "consumo"
STAT_COST = "costo"
CATEGORY_PREFIX = "cat_"
# Order in which the portal lists the categories ("altro" last): the cards keep it, colors follow it.
CATEGORY_ORDER = (
    "comfort_ambientale",
    "standby",
    "lavare",
    "elettronica_luci",
    "refrigerare",
    "cucinare",
    "ricarica_elettrica",
    "altro",
)


def supply_key(pod: str) -> str:
    """Stable, non-reversible key of a supply, used in unique ids and statistic ids."""
    return hashlib.sha256(pod.strip().upper().encode()).hexdigest()[:10]


# Gas: the customer area gives one value per month, the volume measured by the meter in m³, and per day only where
# the meter sends daily readings (none on 2026-11-26). The months and the days are asked again for this many months
# back, in case a reading arrives late or is corrected; at most GAS_HISTORY_YEARS years of history on the first import.
GAS_RECHECK_MONTHS = 3
GAS_HISTORY_YEARS = 3
# The bill converts the m³ of the meter to standard cubic metres with the conversion coefficient C printed on it:
# Smc = m³ x C. The prices and the costs of gas are per Smc. 1 (m³ counted as Smc) when not entered.
GAS_C = "gas_c"
GAS_C_DEFAULT = 1.0
GAS_C_RANGE = (0.6, 1.1)
# Gas statistics in m³ of the meter (the default) or in kWh: Smc x the gross calorific value (PCS) of the bill, in
# kWh per Smc.
GAS_UNIT = "gas_unit"
GAS_UNIT_M3 = "m3"
GAS_UNIT_KWH = "kwh"
GAS_UNITS = (GAS_UNIT_M3, GAS_UNIT_KWH)
GAS_PCS = "gas_pcs"
# kWh per Smc: 0.03852 GJ/Smc, the reference value of the ARERA tariff tables; the PCS of a bill depends on its area.
GAS_PCS_DEFAULT = 10.7
GAS_PCS_RANGE = (8.0, 13.0)


def gas_smc_per_m3(options) -> float:
    """Smc per m³ of the meter: the conversion coefficient C of the bill, 1 when it is not entered."""
    return float(options.get(GAS_C) or GAS_C_DEFAULT)


def gas_factor(options) -> float:
    """Unit of the gas statistics per m³ of the meter: 1 when they are in m³; in kWh, C x the PCS (kWh per Smc)."""
    if options.get(GAS_UNIT, GAS_UNIT_M3) != GAS_UNIT_KWH:
        return 1.0
    return gas_smc_per_m3(options) * float(options.get(GAS_PCS) or GAS_PCS_DEFAULT)


def statistic_prefix(key: str, commodity: str = COMMODITY_POWER) -> str:
    return f"{DOMAIN}:{commodity}_{key}"
