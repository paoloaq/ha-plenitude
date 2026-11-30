"""Supplies without the consumption analysis: the monthly meter readings as long-term statistics, one row per day.

Some accounts have no consumption analysis (``flagMidori`` false, no entry in the energy profile): the customer area
shows them only the readings of the meter, one per month, from ``GET /api/consumptionData`` (issue #4). Each reading
covers the days from the previous reading to its ``lastReadingDate``: its value is spread evenly over those days, so
that the Energy dashboard shows the right total of every period without a spike on the day of the reading.

- Electricity: kWh per time band (F1, F2, F3). Statistics ``plenitude:luce_<key>_consumo``, ``_f1``, ``_f2``,
  ``_f3`` and, with a price or a cost, ``_costo`` (each band at its own price).
- Gas: Smc, written as m³ in ``plenitude:gas_<key>_consumo`` and ``_costo``, as for the gas with the analysis.

The readings are kept in the storage of the entry: ``consumptionData`` may show only the last months, and a reading
that is no longer listed must not disappear from the statistics. The history is small: every sync that finds
something new rewrites all of it, with the sums from the first day.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
from collections.abc import Iterable
from datetime import date, timedelta

from homeassistant.components.recorder.models import StatisticData
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.util import dt as dt_util

from .api import ROME, MonthlyReading
from .bands import BANDS, F1
from .coordinator import PlenitudeCoordinator, PlenitudeData, _midnight_utc
from .costs import hour_price
from .gas import GasCoordinator

_LOGGER = logging.getLogger(__name__)

# A reading more than this many days after the previous one starts a new period of its own (one month back), as
# the first reading does: the readings in between are missing, and spreading over them would make up consumption.
MAX_PERIOD_DAYS = 62
STATE_READINGS = "monthly_readings"


def _month_before(day: date) -> date:
    """The same day of the previous month, or its last day when it is shorter."""
    year, month = (day.year, day.month - 1) if day.month > 1 else (day.year - 1, 12)
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def reading_periods(readings: Iterable[MonthlyReading]) -> list[tuple[date, date, MonthlyReading]]:
    """First and last day covered by each reading: from the day after the previous reading to its own date.

    The first reading, or one far from the previous, covers one month back: a reading of 31/10 covers October, one of
    15/11 the days from 16/10.
    """
    periods: list[tuple[date, date, MonthlyReading]] = []
    previous: date | None = None
    for reading in sorted(readings, key=lambda r: r.end):
        if previous is not None and 0 < (reading.end - previous).days <= MAX_PERIOD_DAYS:
            start = previous + timedelta(days=1)
        else:
            start = _month_before(reading.end) + timedelta(days=1)
        periods.append((start, reading.end, reading))
        previous = reading.end
    return periods


def spread(readings: Iterable[MonthlyReading], today: date) -> dict[str, dict[date, float]]:
    """Daily values: ``total`` and, for electricity, each band, every reading spread evenly over its days.

    Only the readings up to ``today``: a reading is a measure of the past, a later date would write rows in the future.
    """
    series: dict[str, dict[date, float]] = {"total": {}}
    for start, end, reading in reading_periods(r for r in readings if r.end <= today):
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        for key, value in {"total": reading.total, **reading.bands}.items():
            share = value / len(days)
            series.setdefault(key, {}).update({day: share for day in days})
    return series


def _to_state(readings: Iterable[MonthlyReading]) -> list[dict]:
    return [
        {"month": f"{r.month[0]:04d}-{r.month[1]:02d}", "end": r.end.isoformat(), "total": r.total, "bands": r.bands}
        for r in sorted(readings, key=lambda r: r.end)
    ]


def _from_state(items: list[dict] | None) -> list[MonthlyReading]:
    readings = []
    for item in items or []:
        year, month = item["month"].split("-")
        readings.append(
            MonthlyReading(
                month=(int(year), int(month)),
                end=date.fromisoformat(item["end"]),
                total=float(item["total"]),
                bands={key: float(value) for key, value in (item.get("bands") or {}).items()},
            )
        )
    return readings


class _MonthlyReadings:
    """Reading, keeping and spreading the monthly readings. Mixed into a ``PlenitudeCoordinator``."""

    needs_analysis = False

    def _stored_readings(self: PlenitudeCoordinator) -> list[MonthlyReading]:  # type: ignore[misc]
        return _from_state(self._state.get(STATE_READINGS))

    async def _fetch_readings(self: PlenitudeCoordinator, today: date) -> list[MonthlyReading]:  # type: ignore[misc]
        """The stored readings updated with those of the customer area (a new value of a date replaces the old)."""
        await self._ensure_supply(today)
        assert self._account and self.supply
        account, supply = self._account, self.supply
        fetched = await self._call(lambda: self.client.get_monthly_readings(account, supply))
        readings = {reading.end: reading for reading in _from_state(self._state.get(STATE_READINGS))}
        readings.update({reading.end: reading for reading in fetched})
        if not fetched:
            _LOGGER.info("Plenitude: no monthly reading available yet")
        self._state[STATE_READINGS] = _to_state(readings.values())
        return list(readings.values())


class MonthlyPowerCoordinator(_MonthlyReadings, PlenitudeCoordinator):
    """One electricity supply without the consumption analysis: daily rows from the monthly readings by band."""

    def _hour_price_of(self, band_name: str) -> float:
        """EUR per kWh of a band as in the cost statistic: price, costs per kWh and percentages."""
        return hour_price(band_name, self.config_entry.options, self.cost_items)

    def _day_cost(self, series: dict[str, dict[date, float]], day: date) -> float:
        bands = {name: series[name][day] for name in BANDS if day in series.get(name, {})}
        if not bands:  # a reading without bands: the price of F1, the single price for a single-price offer
            return series["total"][day] * self._hour_price_of(F1)
        return sum(kwh * self._hour_price_of(name) for name, kwh in bands.items())

    async def _sync(self) -> PlenitudeData:
        today = dt_util.now(ROME).date()
        if STATE_READINGS in self._state:
            # New prices or costs: rewritten from the stored readings at once, before asking the customer area.
            await self._write(spread(self._stored_readings(), today))
        series = spread(await self._fetch_readings(today), today)
        await self._write(series)
        self._state["gaps_checked"] = today.isoformat()
        await self._save()
        return self._monthly_summary(series)

    async def _write(self, series: dict[str, dict[date, float]]) -> None:
        """Rewrite the statistics when the series or the prices changed since the last write."""
        signature = self._cost_signature()
        rounded = {key: [[d.isoformat(), round(v, 6)] for d, v in sorted(v.items())] for key, v in series.items()}
        digest = hashlib.sha256(json.dumps(rounded, sort_keys=True).encode()).hexdigest()[:16]
        written = f"{digest}|{signature}"
        if self._state.get("monthly_written") == written:
            return
        total = series.get("total", {})
        ids = [self.energy_id, self.cost_id, *map(self.band_id, BANDS)]
        first = min(total) if total else None
        previous_first = self._state.get("first_day")
        if not total or (previous_first and first and first.isoformat() != previous_first):
            self._clear(ids)  # rows before the new first day would keep sums that do not follow the new ones
        if not self.has_cost:
            self._clear([self.cost_id])
        if total:
            rows: dict[str, list[StatisticData]] = {}
            sums: dict[str, float] = {}

            def add(statistic_id: str, day: date, value: float) -> None:
                # The sums add up the rounded values: a spread reading has many periodic decimals.
                value = round(value, 6)
                sums[statistic_id] = sums.get(statistic_id, 0.0) + value
                rows.setdefault(statistic_id, []).append(
                    StatisticData(start=_midnight_utc(day), state=value, sum=round(sums[statistic_id], 6))
                )

            for day in sorted(total):
                add(self.energy_id, day, total[day])
                for name in BANDS:
                    if day in series.get(name, {}):
                        add(self.band_id(name), day, series[name][day])
                if self.has_cost:
                    add(self.cost_id, day, self._day_cost(series, day))
            for statistic_id, data in rows.items():
                async_add_external_statistics(self.hass, self._metadata(statistic_id), data)
            self._state["first_day"] = first.isoformat() if first else None
            _LOGGER.debug("Plenitude monthly readings: %d days written from %s", len(total), first)
        else:
            self._state.pop("first_day", None)
        self._state["monthly_written"] = written
        self._state["price_signature"] = signature
        await self._written()

    def _monthly_summary(self, series: dict[str, dict[date, float]]) -> PlenitudeData:
        """The last day with a value (a share of the last reading) and the last reading, by its month."""
        total = series.get("total", {})
        if not total:
            return PlenitudeData()
        last_day = max(total)
        cost = self._day_cost(series, last_day) if self.has_cost else None
        return PlenitudeData(
            last_day=last_day,
            last_day_kwh=round(total[last_day], 3),
            last_day_cost=round(cost, 2) if cost is not None else None,
        )

    async def _summary(self) -> PlenitudeData:
        return self._monthly_summary(spread(self._stored_readings(), dt_util.now(ROME).date()))


class MonthlyGasCoordinator(_MonthlyReadings, GasCoordinator):
    """One gas supply without the consumption analysis: daily rows in m³ from the monthly readings."""

    async def _sync(self) -> PlenitudeData:
        today = dt_util.now(ROME).date()
        if STATE_READINGS in self._state:
            await self._write(spread(self._stored_readings(), today)["total"])
        series = spread(await self._fetch_readings(today), today)["total"]
        await self._write(series)
        self._state["gaps_checked"] = today.isoformat()
        await self._save()
        return self._gas_summary(series)

    async def _summary(self) -> PlenitudeData:
        return self._gas_summary(spread(self._stored_readings(), dt_util.now(ROME).date())["total"])
