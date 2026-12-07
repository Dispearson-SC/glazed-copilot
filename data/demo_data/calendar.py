"""Mexican calendar: holidays, school breaks and the derived date columns the ETL validates (CA01/CA02)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """n-th occurrence (n >= 0) of ``weekday`` (Mon=0) in a month, or the last one when n < 0."""
    d = date(year, month, 1)
    offset = (weekday - d.weekday()) % 7
    if n < 0:
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        last = nxt - timedelta(days=1)
        return last - timedelta(days=(last.weekday() - weekday) % 7)
    return d + timedelta(days=offset + 7 * n)


def holidays(year: int) -> dict[date, str]:
    """Fixed and movable Mexican holidays of one year (names in Spanish, as the app shows them).
    A name may cover several consecutive days (Buen Fin runs Thursday-Monday)."""
    e = easter(year)
    revolution = _nth_weekday(year, 11, 0, 2)  # third Monday of November
    out = {
        date(year, 1, 1): "Año Nuevo",
        date(year, 1, 6): "Día de Reyes",
        date(year, 2, 2): "Día de la Candelaria",
        _nth_weekday(year, 2, 0, 0): "Día de la Constitución",
        _nth_weekday(year, 3, 0, 2): "Natalicio de Benito Juárez",
        e - timedelta(days=4): "Jueves Santo",
        e - timedelta(days=3): "Viernes Santo",
        date(year, 5, 1): "Día del Trabajo",
        _nth_weekday(year, 5, 6, 1): "Día de las Madres",
        _nth_weekday(year, 6, 6, 2): "Día del Padre",
        date(year, 9, 16): "Día de la Independencia",
        date(year, 11, 2): "Día de Muertos",
        revolution: "Día de la Revolución",
        date(year, 12, 12): "Día de la Virgen de Guadalupe",
        date(year, 12, 25): "Navidad",
    }
    for back in range(1, 5):  # Buen Fin: the long weekend before the Revolution holiday
        out.setdefault(revolution - timedelta(days=back), "Buen Fin")
    return out


def _school_breaks(year: int) -> list[tuple[date, date]]:
    """Mexican basic-education breaks: summer, winter and the two Easter weeks."""
    e = easter(year)
    return [
        (date(year, 7, 15), date(year, 8, 20)),  # verano
        (date(year, 12, 19), date(year + 1, 1, 6)),  # invierno
        (e - timedelta(days=9), e + timedelta(days=4)),  # Semana Santa
        (_nth_weekday(year, 3, 0, 2), _nth_weekday(year, 3, 0, 2) + timedelta(days=4)),  # descanso de marzo
    ]


@dataclass(frozen=True)
class CalendarDay:
    date: date
    day_of_week: str
    iso_week: int
    month: int
    year: int
    quarter_idx: int
    is_weekend: bool
    is_holiday: bool
    holiday_name: str | None
    is_school_break: bool
    month_index: int  # 0..11, handy for the seasonal factor
    day_index: int  # 0..365 position inside the window


def iso_week(d: date) -> int:
    return d.isocalendar().week


def is_school_break(d: date) -> bool:
    return any(start <= d <= end for start, end in _school_breaks(d.year))


def build(start: date, end: date) -> list[CalendarDay]:
    """One row per date in [start, end]; derived columns follow the ETL rules CA01/CA02."""
    hol = {}
    for y in range(start.year - 1, end.year + 2):
        hol.update(holidays(y))
    out: list[CalendarDay] = []
    d, i = start, 0
    while d <= end:
        out.append(CalendarDay(
            date=d,
            day_of_week=WEEKDAY_ABBR[d.weekday()],
            iso_week=iso_week(d),
            month=d.month,
            year=d.year,
            quarter_idx=(d.month - 1) // 3,  # 0-based, as CA01 expects
            is_weekend=d.weekday() >= 5,
            is_holiday=d in hol,
            holiday_name=hol.get(d),
            is_school_break=is_school_break(d),
            month_index=d.month - 1,
            day_index=i,
        ))
        d += timedelta(days=1)
        i += 1
    return out
