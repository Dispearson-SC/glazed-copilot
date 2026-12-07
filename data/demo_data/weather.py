"""Daily weather per site: Mexican climatology, a wet season and day-to-day noise (all deterministic)."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date

from . import catalog
from .calendar import CalendarDay

# Monthly climatology per climate key: mean daily max (C), mean daily min (C), rain probability (0..1).
CLIMATES: dict[str, tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]] = {
    # highland Mexico City: mild all year, wet May-October
    "cdmx": (
        (22, 24, 26, 27, 27, 25, 24, 24, 23, 23, 23, 22),
        (7, 8, 10, 12, 13, 13, 12, 12, 12, 10, 8, 7),
        (0.05, 0.05, 0.08, 0.15, 0.35, 0.60, 0.68, 0.66, 0.60, 0.30, 0.10, 0.05),
    ),
    "gdl": (
        (25, 27, 29, 31, 32, 30, 27, 27, 27, 27, 26, 25),
        (10, 11, 13, 15, 17, 18, 17, 17, 17, 15, 12, 10),
        (0.04, 0.03, 0.03, 0.06, 0.15, 0.48, 0.62, 0.60, 0.45, 0.14, 0.05, 0.04),
    ),
    "mty": (
        (21, 24, 27, 30, 33, 34, 34, 34, 31, 27, 23, 21),
        (9, 11, 14, 18, 21, 23, 23, 23, 21, 17, 12, 9),
        (0.05, 0.05, 0.06, 0.10, 0.20, 0.28, 0.20, 0.22, 0.35, 0.20, 0.08, 0.05),
    ),
    "pue": (
        (22, 24, 26, 27, 27, 25, 24, 24, 23, 23, 23, 22),
        (5, 7, 9, 11, 12, 12, 11, 11, 11, 9, 7, 5),
        (0.04, 0.04, 0.07, 0.14, 0.34, 0.58, 0.64, 0.62, 0.58, 0.28, 0.09, 0.04),
    ),
    # Mérida: tropical, wet June-October
    "mid": (
        (29, 31, 33, 35, 35, 34, 34, 34, 33, 31, 30, 29),
        (18, 19, 20, 22, 23, 24, 23, 23, 23, 22, 20, 19),
        (0.10, 0.06, 0.05, 0.07, 0.15, 0.45, 0.52, 0.55, 0.58, 0.40, 0.18, 0.12),
    ),
}

# Consecutive rain days are correlated: a wet day more than doubles the chance of another one.
RAIN_PERSISTENCE = 0.45


@dataclass(frozen=True)
class WeatherDay:
    site_id: str
    day: CalendarDay
    temp_max_c: float
    temp_min_c: float
    precip_mm: float

    @property
    def is_wet(self) -> bool:
        return self.precip_mm >= 1.0


def _rain_mm(rng: random.Random) -> float:
    """Rainfall of a rainy day: mostly light showers, occasionally a downpour."""
    return round(min(48.0, rng.lognormvariate(1.25, 0.75)), 1)


def build(days: list[CalendarDay], sites: tuple[catalog.Site, ...] = catalog.SITES,
          seed: int = 2026) -> list[WeatherDay]:
    """One row per site x day, covering every calendar date."""
    out: list[WeatherDay] = []
    for site_index, site in enumerate(sites):
        mean_max, mean_min, rain_p = CLIMATES[site.climate]
        rng = random.Random(f"{seed}:weather:{site.site_id}")
        # month x day window means, smoothed so temperatures do not jump on the 1st of a month
        wet_yesterday = False
        temp_drift = 0.0
        for day in days:
            m = day.month_index
            lo = mean_max[m]
            hi = mean_min[m]
            phase = math.cos(2.0 * math.pi * (day.date.timetuple().tm_yday - 140) / 365.25)
            drift = temp_drift = 0.72 * temp_drift + rng.gauss(0.0, 0.85)
            t_max = lo + 2.6 * phase + drift + rng.gauss(0.0, 0.6)
            t_min = hi + 1.6 * phase + 0.6 * drift + rng.gauss(0.0, 0.7)
            p_wet = min(0.92, rain_p[m] * (2.0 if wet_yesterday else 1.0))
            wet = rng.random() < p_wet * (1.0 + RAIN_PERSISTENCE) / (1.0 + p_wet * RAIN_PERSISTENCE)
            precip = _rain_mm(rng) if wet else 0.0
            wet_yesterday = wet
            out.append(WeatherDay(
                site_id=site.site_id,
                day=day,
                temp_max_c=round(t_max, 1),
                # a "max" below the "min" would be swapped by the ETL (WX03): keep a sane diurnal range
                temp_min_c=round(min(t_min, t_max - 3.0), 1),
                precip_mm=precip,
            ))
    return out
