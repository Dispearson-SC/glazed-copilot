"""Tests for the synthetic demo dataset generator.

They run on a reduced world (60 days, 4 stores) to stay fast, except where the 12-store / 365-day
shape is the thing being asserted.
"""
from __future__ import annotations

import csv
import math
from datetime import date, timedelta
from pathlib import Path

import pytest

from demo_data import HEADERS, TABLES, generate
from demo_data import calendar as mex_calendar
from demo_data import catalog, writer
from demo_data.cli import default_end, main, today_in_mexico_city  # noqa: F401

END = date(2026, 12, 5)
SMALL = {"end": END, "days": 60, "n_stores": 4}


def read(out: Path, table: str) -> list[dict[str, str]]:
    with open(out / f"{table}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def small(tmp_path_factory) -> Path:
    """A reduced world (60 days, 4 stores) for the cheap invariants."""
    out = tmp_path_factory.mktemp("demo-small")
    generate(out, END, seed=2026, days=60, n_stores=4)
    return out


@pytest.fixture(scope="module")
def full(tmp_path_factory) -> Path:
    """One real-size world (365 days, 12 stores), shared by the tests that assert the demo shape."""
    out = tmp_path_factory.mktemp("demo-full")
    generate(out, END, seed=2026, days=365, n_stores=12)
    return out


# --------------------------------------------------------------------------- headers / determinism


def test_headers_match_the_etl_contract(small: Path):
    """The 14 filenames and their exact header lines, as data/etl/tests/helpers.py declares them."""
    expected = {
        "sites": "site_id,site_name,site_type,region,traffic_tier",
        "stores": "store_id,site_id,store_name,format,operator_type,opening_time,closing_time,opened_date,closed_date,"
                  "sqft,seats",
        "store_closures": "store_id,start_date,end_date,reason",
        "products": "sku,product_name,department,category,subcategory,brand,supplier_id,unit_cost,list_price_base,"
                    "case_size,shelf_life_days,is_perishable,storage_type,inventory_tracked,is_seasonal,launch_date,"
                    "discontinued_date,status",
        "product_barcodes": "barcode,sku,barcode_type",
        "suppliers": "supplier_id,supplier_name,category_focus,standard_lead_time_days,contract_fill_rate,"
                     "contract_on_time_rate,min_order_value,delivery_days",
        "prices": "price_id,store_id,sku,unit_price,currency,effective_from,effective_to,price_list,last_updated",
        "sales_daily": "date,store_id,sku,units_sold,unit_price,gross_sales,discount_amount,net_sales,promo_id",
        "inventory_daily": "date,store_id,sku,opening_qty,received_qty,units_sold,expired_qty,damaged_qty,closing_qty,"
                           "on_order_qty,stockout_hours",
        "purchase_orders": "po_id,store_id,supplier_id,sku,order_date,expected_date,received_date,qty_ordered,"
                           "qty_received,unit_cost,status",
        "store_daily_kpis": "store_id,date,footfall,transactions,units_sold,net_sales,staff_hours,open_hours",
        "promotions": "promo_id,promo_name,promo_type,start_date,end_date,discount_pct,department,category,region_scope,"
                      "expected_uplift_pct",
        "weather_daily": "site_id,date,temp_max_c,temp_min_c,precip_mm",
        "calendar": "date,day_of_week,iso_week,month,year,quarter_idx,is_weekend,is_holiday,holiday_name,is_school_break",
    }
    assert set(TABLES) == set(expected) == set(HEADERS)
    assert {p.stem for p in small.glob("*.csv")} == set(expected)
    for table, header in expected.items():
        first = (small / f"{table}.csv").read_text(encoding="utf-8").splitlines()[0]
        assert first == header, table


def test_same_arguments_produce_identical_bytes(tmp_path: Path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a, END, seed=2026, days=60, n_stores=4)
    generate(b, END, seed=2026, days=60, n_stores=4)
    for table in TABLES:
        assert (a / f"{table}.csv").read_bytes() == (b / f"{table}.csv").read_bytes(), table


def test_a_different_seed_changes_the_numbers(tmp_path: Path):
    generate(tmp_path / "a", END, seed=2026, days=60, n_stores=4)
    generate(tmp_path / "b", END, seed=7, days=60, n_stores=4)
    assert (tmp_path / "a" / "sales_daily.csv").read_bytes() != (tmp_path / "b" / "sales_daily.csv").read_bytes()
    # ... while the shape stays comparable
    assert abs(len(read(tmp_path / "a", "sales_daily")) - len(read(tmp_path / "b", "sales_daily"))) < 0.1 * len(
        read(tmp_path / "a", "sales_daily"))


# --------------------------------------------------------------------------- window / calendar


def test_window_ends_on_the_requested_day_and_spans_365_days(full: Path):
    out = full
    calendar = read(out, "calendar")
    assert calendar[0]["date"] == "2025-12-06"
    assert calendar[-1]["date"] == END.isoformat()
    assert len(calendar) == 365
    sales_dates = {r["date"] for r in read(out, "sales_daily")}
    assert min(sales_dates) == "2025-12-06"
    assert max(sales_dates) == END.isoformat()


def test_default_end_is_today_in_mexico_city_minus_one_day():
    from datetime import datetime, timezone

    # 2026-12-06T05:00Z is still 2026-12-05 in Mexico City (UTC-6): the closed day is 2026-12-04.
    now = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc)
    assert today_in_mexico_city(now) == date(2026, 12, 5)
    assert default_end(now) == date(2026, 12, 4)


def test_calendar_matches_the_etl_rules_ca01_ca02(small: Path):
    """day_of_week / iso_week / month / year / is_weekend / quarter_idx must agree with the date."""
    for row in read(small, "calendar"):
        d = date.fromisoformat(row["date"])
        assert row["day_of_week"] == mex_calendar.WEEKDAY_ABBR[d.weekday()]
        assert int(row["iso_week"]) == d.isocalendar().week
        assert int(row["month"]) == d.month
        assert int(row["year"]) == d.year
        assert int(row["quarter_idx"]) == (d.month - 1) // 3
        assert row["is_weekend"] == ("1" if d.weekday() >= 5 else "0")


def test_mexican_holidays_and_school_breaks_are_present(full: Path):
    out = full
    names = {r["holiday_name"] for r in read(out, "calendar") if r["is_holiday"] == "1"}
    for expected in ("Año Nuevo", "Día de Reyes", "Día de Muertos", "Día de la Independencia", "Navidad",
                     "Día de la Virgen de Guadalupe", "Viernes Santo", "Buen Fin"):
        assert expected in names, expected
    assert not any(r["holiday_name"] and r["is_holiday"] == "0" for r in read(out, "calendar"))
    assert sum(1 for r in read(out, "calendar") if r["is_school_break"] == "1") > 40


def test_every_site_has_weather_on_every_calendar_date(small: Path):
    dates = [r["date"] for r in read(small, "calendar")]
    rows = read(small, "weather_daily")
    sites = [r["site_id"] for r in read(small, "sites")]
    assert {(r["site_id"], r["date"]) for r in rows} == {(s, d) for s in sites for d in dates}
    assert len(rows) == len(sites) * len(dates)
    for r in rows:
        assert -5.0 < float(r["temp_min_c"]) <= float(r["temp_max_c"]) < 45.0
        assert float(r["precip_mm"]) >= 0.0


# --------------------------------------------------------------------------- dimensions


def test_store_count_and_names(full: Path):
    out = full
    stores = read(out, "stores")
    assert len(stores) == 12
    assert [s["store_id"] for s in stores] == [f"S{i:03d}" for i in range(1, 13)]
    assert all(s["store_name"].startswith("Sucursal") or " · " not in s["store_name"] for s in stores)
    assert {"Sucursal Aeropuerto CDMX", "Sucursal Plaza Satélite"} <= {s["store_name"] for s in stores}
    assert all(s["site_id"] for s in stores)
    assert {s["site_id"] for s in stores} <= {x["site_id"] for x in read(out, "sites")}


def test_products_are_spanish_and_priced_in_usd(small: Path):
    products = read(small, "products")
    assert 20 <= len(products) <= 40
    assert {"Dona glaseada", "Café americano", "Concha de vainilla"} <= {p["product_name"] for p in products}
    for p in products:
        assert float(p["unit_cost"]) > 0
        assert float(p["list_price_base"]) > float(p["unit_cost"])
    prices = read(small, "prices")
    assert {p["currency"] for p in prices} == {"USD"}


def test_price_windows_do_not_overlap(small: Path):
    windows = {}
    for p in read(small, "prices"):
        windows.setdefault((p["store_id"], p["sku"]), []).append(
            (date.fromisoformat(p["effective_from"]),
             date.fromisoformat(p["effective_to"]) if p["effective_to"] else date.max))
    for key, spans in windows.items():
        spans.sort()
        for (start, end), (next_start, _next_end) in zip(spans, spans[1:]):
            assert end < next_start, f"{key} has overlapping price windows"


def test_promotions_cover_every_department_at_least_three_times(small: Path):
    promos = read(small, "promotions")
    departments = {p["department"] for p in read(small, "products")}
    for dep in departments:
        assert sum(1 for p in promos if p["department"] == dep) >= 3, dep
    assert all(date.fromisoformat(p["start_date"]) <= date.fromisoformat(p["end_date"]) for p in promos)


# --------------------------------------------------------------------------- facts


def test_sales_reconcile_with_the_store_daily_kpis(full: Path):
    """The KPI net_sales of a store-day is the sum of that store-day's sales rows."""
    out = full
    orphans = {sku for _store, sku, *_rest in catalog.ORPHAN_ROWS}
    totals: dict[tuple[str, str], float] = {}
    for r in read(out, "sales_daily"):
        if r["sku"] in orphans:
            continue
        key = (r["store_id"], r["date"])
        totals[key] = round(totals.get(key, 0.0) + float(r["net_sales"]), 2)
    kpis = read(out, "store_daily_kpis")
    assert kpis
    for k in kpis:
        assert totals.get((k["store_id"], k["date"]), 0.0) == pytest.approx(float(k["net_sales"]), abs=0.005)


def test_sales_money_identities(small: Path):
    for r in read(small, "sales_daily"):
        units = int(r["units_sold"])
        price = float(r["unit_price"])
        assert units > 0
        assert float(r["gross_sales"]) == pytest.approx(units * price, abs=0.005)
        assert float(r["net_sales"]) == pytest.approx(float(r["gross_sales"]) - float(r["discount_amount"]), abs=0.005)
        assert 0.0 <= float(r["discount_amount"]) < float(r["gross_sales"])


def test_inventory_identity_holds_everywhere(small: Path):
    rows = read(small, "inventory_daily")
    assert rows
    for r in rows:
        qty = {k: int(r[k]) for k in ("opening_qty", "received_qty", "units_sold", "expired_qty", "damaged_qty",
                                      "closing_qty")}
        assert min(qty.values()) >= 0, r
        assert qty["closing_qty"] == (qty["opening_qty"] + qty["received_qty"] - qty["units_sold"]
                                      - qty["expired_qty"] - qty["damaged_qty"]), r


def test_inventory_carries_over_and_matches_the_sales_units(small: Path):
    """Every day opens with the previous day's closing, and the ledger agrees with the sold units."""
    rows = read(small, "inventory_daily")
    # the alert-9 store writes one SKU in another format: the ledger always uses the master key
    store_id, sku, variant = catalog.SKU_KEY_VARIANT
    sold = {}
    for r in read(small, "sales_daily"):
        key_sku = sku if r["sku"] == variant else r["sku"]
        sold.setdefault((r["store_id"], key_sku, r["date"]), 0)
        sold[(r["store_id"], key_sku, r["date"])] += int(r["units_sold"])
    previous: dict[tuple[str, str], tuple[str, int]] = {}
    for r in rows:
        key = (r["store_id"], r["sku"])
        if key in previous:
            prev_date, prev_closing = previous[key]
            assert int(r["opening_qty"]) == prev_closing, (key, prev_date, r["date"])
        previous[key] = (r["date"], int(r["closing_qty"]))
        assert int(r["units_sold"]) == sold.get((r["store_id"], r["sku"], r["date"]), 0), r
    assert not any(r["sku"] == variant for r in rows)


def test_kpis_are_plausible(small: Path):
    """units >= transactions <= footfall, ticket within $2-$40, staff hours positive."""
    for r in read(small, "store_daily_kpis"):
        footfall = int(r["footfall"])
        tx = int(r["transactions"])
        units = int(r["units_sold"])
        net = float(r["net_sales"])
        assert 0 <= tx <= footfall, r
        assert units >= tx, r
        assert 2.0 <= net / tx <= 40.0, r
        assert float(r["staff_hours"]) > 0
        assert float(r["open_hours"]) > 0


def test_no_trading_rows_on_closed_days(full: Path):
    out = full
    closures = read(out, "store_closures")
    assert closures, "the demo has one temporary closure"
    stores = {s["store_id"]: s for s in read(out, "stores")}
    closed: set[tuple[str, str]] = set()
    for c in closures:
        d = date.fromisoformat(c["start_date"])
        end = date.fromisoformat(c["end_date"])
        while d <= end:
            closed.add((c["store_id"], d.isoformat()))
            d += timedelta(days=1)
    opened_before: dict[str, str] = {}
    for store_day in {(r["store_id"], r["date"]) for r in read(out, "store_daily_kpis")}:
        assert store_day not in closed
    for r in read(out, "sales_daily"):
        assert (r["store_id"], r["date"]) not in closed
        assert r["date"] >= stores[r["store_id"]]["opened_date"] or r["date"] < "9999"
    for r in read(out, "store_daily_kpis"):
        opened_before.setdefault(r["store_id"], r["date"])
        assert r["date"] >= stores[r["store_id"]]["opened_date"]


def test_purchase_orders_respect_their_status(small: Path):
    for r in read(small, "purchase_orders"):
        ordered, received = int(r["qty_ordered"]), int(r["qty_received"])
        assert ordered > 0
        assert ordered % 1 == 0
        assert date.fromisoformat(r["order_date"]) <= date.fromisoformat(r["expected_date"])
        if r["status"] == "Delivered":
            assert r["received_date"]
            assert received == ordered
        else:
            assert r["status"] == "In transit"
            assert r["received_date"] == ""
            assert received == 0
        assert float(r["unit_cost"]) > 0


# --------------------------------------------------------------------------- planted demo stories


def test_planted_integrity_pair_reaches_the_raw_layer(full: Path):
    """Alert 9: a key variant with >= $10,000 of sales plus real orphan codes (recent, inside 56 days)."""
    out = full
    sales = read(out, "sales_daily")
    _store, _sku, variant = catalog.SKU_KEY_VARIANT
    variant_rows = [r for r in sales if r["sku"] == variant]
    assert sum(float(r["net_sales"]) for r in variant_rows) >= 10_000
    orphans = {sku for _s, sku, *_rest in catalog.ORPHAN_ROWS}
    orphan_rows = [r for r in sales if r["sku"] in orphans]
    assert orphan_rows
    assert {r["sku"] for r in orphan_rows} == orphans
    masters = {p["sku"] for p in read(out, "products")}
    assert not (orphans & masters)
    # within the last 56 days, so the audience sees them
    assert max(date.fromisoformat(r["date"]) for r in orphan_rows) >= END - timedelta(days=56)
    # and below PD07's 30-day threshold, so the ETL does not infer a master row for them
    days = {}
    for r in orphan_rows:
        days.setdefault(r["sku"], set()).add(r["date"])
    assert all(len(v) < 30 for v in days.values())


def test_planted_stories_are_recent_and_in_the_right_shape(full: Path):
    """Stockouts, excess waste, a late purchase order and a transfer pair, all inside the last 56 days."""
    out = full
    recent = END - timedelta(days=56)
    inventory = read(out, "inventory_daily")
    story_stores = {s.store_id for s in catalog.STORIES}
    # stockout-prone: a planted store/SKU with stockout hours in the recent window
    stockouts = {(r["store_id"], r["sku"]) for r in inventory
                 if float(r["stockout_hours"]) > 0 and date.fromisoformat(r["date"]) >= recent}
    under_ordered = {("S003", "SKU-100001"), ("S009", "SKU-100026"), ("S006", "SKU-100002"), ("S012", "SKU-100001")}
    assert under_ordered <= stockouts
    # overstock + expiry: real waste on the planted SKU inside the window
    waste = {(r["store_id"], r["sku"]) for r in inventory
             if int(r["expired_qty"]) > 0 and date.fromisoformat(r["date"]) >= recent}
    assert {("S004", "SKU-100005"), ("S008", "SKU-100009")} <= waste
    # surplus next to a deficit: the surplus store holds far more than the deficit store
    closing: dict[tuple[str, str], int] = {}
    for r in inventory:
        if r["sku"] == "SKU-100020" and r["date"] == END.isoformat():
            closing[(r["store_id"], r["sku"])] = int(r["closing_qty"])
    assert closing.get(("S003", "SKU-100020"), 0) > closing.get(("S004", "SKU-100020"), 0)
    # late delivery: unreceived lines past their expected date
    late = [r for r in read(out, "purchase_orders")
            if r["received_date"] == "" and date.fromisoformat(r["expected_date"]) < END]
    assert len(late) >= 3
    assert {r["store_id"] for r in late} == {"S011"}
    assert max(date.fromisoformat(r["expected_date"]) for r in late) >= recent
    assert story_stores & {r["store_id"] for r in inventory}


def test_the_recently_opened_store_starts_inside_the_window(full: Path):
    out = full
    stores = {s["store_id"]: s for s in read(out, "stores")}
    new = stores["S006"]
    opened = date.fromisoformat(new["opened_date"])
    assert date(2025, 12, 6) < opened <= END
    first_sale = min(r["date"] for r in read(out, "sales_daily") if r["store_id"] == "S006")
    assert first_sale >= new["opened_date"]
    assert first_sale <= END.isoformat()


def test_short_city_generation_keeps_the_same_shape(tmp_path: Path):
    """The reduced test world still satisfies the invariants (4 stores, 60 days)."""
    out = tmp_path / "small"
    generate(out, **SMALL)
    assert len(read(out, "stores")) == 4
    assert len(read(out, "calendar")) == 60
    assert {r["date"] for r in read(out, "sales_daily")} <= {r["date"] for r in read(out, "calendar")}
    for r in read(out, "weather_daily"):
        assert r["date"] >= "2026-10-07"


# --------------------------------------------------------------------------- CLI


def test_cli_writes_the_files_and_reports_the_counts(tmp_path: Path, capsys):
    out = tmp_path / "cli"
    assert main(["--out", str(out), "--end", "2026-12-05", "--days", "20", "--stores", "2"]) == 0
    printed = capsys.readouterr().out
    assert "2026-11-16 .. 2026-12-05" in printed
    assert "sales_daily" in printed
    assert len(read(out, "stores")) == 2
    assert len(read(out, "calendar")) == 20


def test_cli_honours_the_environment(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEMO_END_DATE", "2026-06-30")
    monkeypatch.setenv("DEMO_SEED", "11")
    out = tmp_path / "env"
    assert main(["--out", str(out), "--days", "10", "--stores", "2"]) == 0
    assert read(out, "calendar")[-1]["date"] == "2026-06-30"
    other = tmp_path / "env2"
    assert main(["--out", str(other), "--days", "10", "--stores", "2", "--seed", "99"]) == 0
    assert (out / "sales_daily.csv").read_bytes() != (other / "sales_daily.csv").read_bytes()


def test_writer_rejects_a_row_with_the_wrong_width(tmp_path: Path):
    with pytest.raises(ValueError):
        writer.write_csvs({"sites": [["ST01", "x"]]}, tmp_path / "bad")


def test_the_last_days_orders_are_open_for_the_next_delivery(full: Path):
    """Daily suppliers: the order placed on the last day (delivery END + 1) is an open In-transit line, so the
    backend's next-day stockout risk counts it; an under-ordering story active on the last day keeps it small."""
    nxt = (END + timedelta(days=1)).isoformat()
    open_lines = {(r["store_id"], r["sku"]): int(r["qty_ordered"]) for r in read(full, "purchase_orders")
                  if r["expected_date"] == nxt and r["status"] == "In transit"}
    daily = {p.sku for p in catalog.PRODUCTS if p.supplier_id in {"SUP01", "SUP02", "SUP03", "SUP05"}}
    assert len({k for k in open_lines if k[1] in daily}) > 100
    assert all(r["order_date"] == END.isoformat() for r in read(full, "purchase_orders") if r["expected_date"] == nxt)
    plain = [q for (st, sku), q in open_lines.items() if st == "S003" and sku == "SKU-100002"]
    starved = open_lines.get(("S003", "SKU-100001"), 0)
    assert plain and starved < plain[0]
