"""Write the 14 raw CSVs with exactly the filenames and headers the ETL loads."""
from __future__ import annotations

import csv
from pathlib import Path

# Authoritative header list: data/etl/tests/helpers.py (HEADERS) and data/etl/glazed_etl/loader.py (TABLES).
# The ETL reads every file as VARCHAR, so these strings are the contract; a test asserts the equality.
HEADERS: dict[str, tuple[str, ...]] = {
    "sites": ("site_id", "site_name", "site_type", "region", "traffic_tier"),
    "stores": ("store_id", "site_id", "store_name", "format", "operator_type", "opening_time", "closing_time",
               "opened_date", "closed_date", "sqft", "seats"),
    "store_closures": ("store_id", "start_date", "end_date", "reason"),
    "products": ("sku", "product_name", "department", "category", "subcategory", "brand", "supplier_id", "unit_cost",
                 "list_price_base", "case_size", "shelf_life_days", "is_perishable", "storage_type",
                 "inventory_tracked", "is_seasonal", "launch_date", "discontinued_date", "status"),
    "product_barcodes": ("barcode", "sku", "barcode_type"),
    "suppliers": ("supplier_id", "supplier_name", "category_focus", "standard_lead_time_days", "contract_fill_rate",
                  "contract_on_time_rate", "min_order_value", "delivery_days"),
    "prices": ("price_id", "store_id", "sku", "unit_price", "currency", "effective_from", "effective_to",
               "price_list", "last_updated"),
    "sales_daily": ("date", "store_id", "sku", "units_sold", "unit_price", "gross_sales", "discount_amount",
                    "net_sales", "promo_id"),
    "inventory_daily": ("date", "store_id", "sku", "opening_qty", "received_qty", "units_sold", "expired_qty",
                        "damaged_qty", "closing_qty", "on_order_qty", "stockout_hours"),
    "purchase_orders": ("po_id", "store_id", "supplier_id", "sku", "order_date", "expected_date", "received_date",
                        "qty_ordered", "qty_received", "unit_cost", "status"),
    "store_daily_kpis": ("store_id", "date", "footfall", "transactions", "units_sold", "net_sales", "staff_hours",
                         "open_hours"),
    "promotions": ("promo_id", "promo_name", "promo_type", "start_date", "end_date", "discount_pct", "department",
                   "category", "region_scope", "expected_uplift_pct"),
    "weather_daily": ("site_id", "date", "temp_max_c", "temp_min_c", "precip_mm"),
    "calendar": ("date", "day_of_week", "iso_week", "month", "year", "quarter_idx", "is_weekend", "is_holiday",
                 "holiday_name", "is_school_break"),
}

TABLES = tuple(HEADERS)


def write_csvs(tables: dict[str, list[list[str]]], out_dir: Path) -> dict[str, int]:
    """Write every table (header-only when it has no rows). Returns the row count per table."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for name in TABLES:
        header = HEADERS[name]
        rows = tables.get(name, [])
        path = out_dir / f"{name}.csv"
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh, lineterminator="\n")
            writer.writerow(header)
            for row in rows:
                if len(row) != len(header):
                    raise ValueError(f"{name}: expected {len(header)} columns, got {len(row)}: {row!r}")
                writer.writerow(row)
        counts[name] = len(rows)
    return counts
