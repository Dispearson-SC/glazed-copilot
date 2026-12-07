"""CLI: build the deterministic synthetic demo dataset.

``python -m demo_data --out DIR [--end YYYY-MM-DD] [--seed N] [--days 365] [--stores 12]``

Defaults follow the feature document: 12 months of history ending on the last closed day, which is
"today in Mexico City" (fixed UTC-6, Mexico has no DST since 2022) minus one day. A redeploy therefore
refreshes the data automatically; ``--end`` / ``DEMO_END_DATE`` pin it and ``--seed`` / ``DEMO_SEED``
make two runs byte-identical.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

from . import simulate, writer

DEFAULT_SEED = 2026
DEFAULT_DAYS = 365
DEFAULT_STORES = 12
# Mexico has observed no DST since 2022: the demo clock is a fixed offset, not a tz database lookup.
MEXICO_CITY_OFFSET = timedelta(hours=-6)


def today_in_mexico_city(now: datetime | None = None) -> date:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now.astimezone(timezone.utc) + MEXICO_CITY_OFFSET).date()


def default_end(now: datetime | None = None) -> date:
    """Last closed day: the deploy day in Mexico City minus one day."""
    return today_in_mexico_city(now) - timedelta(days=1)


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def generate(out_dir, end: date, seed: int = DEFAULT_SEED, days: int = DEFAULT_DAYS,
             n_stores: int = DEFAULT_STORES) -> dict:
    """Generate every raw table and write it; returns the row count per table."""
    if days < 1:
        raise ValueError("days must be >= 1")
    if n_stores < 1:
        raise ValueError("stores must be >= 1")
    window = simulate.Window.build(end, days)
    data = simulate.Simulator(window, seed=seed, n_stores=n_stores).run()
    counts = writer.write_csvs(data.tables, out_dir)
    return {"counts": counts, "start": window.start, "end": window.end, "seed": seed}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="demo_data", description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="directory that receives the 14 raw CSVs")
    ap.add_argument("--end", type=parse_date, default=None,
                    help="last day of the window (default: today in Mexico City minus one day; env DEMO_END_DATE)")
    ap.add_argument("--seed", type=int, default=None, help=f"deterministic seed (default {DEFAULT_SEED}; env DEMO_SEED)")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"length of the history (default {DEFAULT_DAYS})")
    ap.add_argument("--stores", type=int, default=DEFAULT_STORES,
                    help=f"number of stores, 1-12 (default {DEFAULT_STORES}; tests use fewer)")
    args = ap.parse_args(argv)

    end = args.end
    if end is None:
        env_end = os.environ.get("DEMO_END_DATE")
        end = parse_date(env_end) if env_end else default_end()
    seed = args.seed
    if seed is None:
        env_seed = os.environ.get("DEMO_SEED")
        seed = int(env_seed) if env_seed else DEFAULT_SEED

    result = generate(args.out, end, seed, args.days, args.stores)
    print(f"demo dataset: {result['start']} .. {result['end']} (seed {seed}, {args.stores} stores) -> {args.out}")
    for table, n in result["counts"].items():
        print(f"  {table:<18}{n:>9,}")
    return 0


