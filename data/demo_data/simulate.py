"""Synthetic raw tables for the Glazed demo dataset.

Everything is a pure function of (end date, window length, seed, number of stores): the same arguments
produce byte-identical CSVs. The generator follows the shape of the company the ETL was written for, so
the cleaning stage finds nothing to repair: every header, key, foreign key, calendar column and money
identity is already correct.

Order of work:
  1. calendar + weather (site x day)      -> dimensions the demand model reads
  2. prices + promotions                  -> what a day's sale is worth
  3. per (store, SKU): demand -> stock -> sales, inventory, purchase orders
  4. store_daily_kpis                     -> the oracle: net sales = sum of the day's sales
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import calendar as mex_calendar
from . import catalog, weather as wx
from .catalog import Product, Store
from .calendar import CalendarDay

MONEY = 2

# Monthly seasonality of the chain (Jan..Dec). December is the peak, February the trough.
MONTH_FACTOR = (1.00, 0.94, 1.00, 1.04, 1.08, 1.10, 1.12, 1.10, 1.05, 1.02, 1.08, 1.12)
# A Mexican holiday lifts the donut/coffee trade, except the two days people stay home.
HOLIDAY_FACTOR = 1.12
HOLIDAY_DAMPENERS = {"Navidad": 0.55, "Año Nuevo": 0.65}
# Weather effect on the temperature-sensitive SKUs: cold days push hot drinks, hot days push cold ones.
TEMP_PIVOT_C = 21.0
RAIN_CONVERSION_LOSS = 0.9  # a rainy day keeps part of the walk-in traffic at home

# Ordering policy of the demo company (used to lay down purchase orders and receptions).
ORDER_COVER = 1.15  # order 15 % above the expected demand (a tight policy: stockouts and some waste)
# The order already placed on the last day for the next delivery (lead 1, daily suppliers) is written as an open
# "In transit" line, sized at this many days of demand minus the closing stock. Without it the backend sees only the
# ~0.15 day of closing stock and its next-day stockout risk (threshold 0.30) fires for about half of every store's
# SKUs, drowning the planted stories. A margin above ORDER_COVER keeps the accidental risk at a few percent.
IN_TRANSIT_COVER = 1.5
DAMAGE_PROBABILITY = 0.004
# Units per transaction, and the share of passers-by who buy (transactions / footfall).
UNITS_PER_TICKET = 1.7
CONVERSION = {"Full Counter": 0.26, "Express Kiosk": 0.33, "Shop-in-Shop": 0.20}
STAFF_PER_COUNTER = {"Full Counter": 2.2, "Express Kiosk": 1.4, "Shop-in-Shop": 1.3}
RETURN_PROBABILITY = 0.0009
RETURN_MIN_DAY_UNITS = 8  # a refund only ever happens on a day the SKU already sold a plausible amount
REFUND_UNITS = 1

WEEKDAYS = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}


def money(x: float) -> str:
    return f"{x + 0.0:.2f}"


def parse_delivery_days(spec: str) -> frozenset[int]:
    """'Mon/Thu' -> {1, 4}; 'Daily' -> every weekday."""
    days = {WEEKDAYS[p.strip()[:3].lower()] for p in (spec or "").replace(",", "/").split("/")
            if p.strip()[:3].lower() in WEEKDAYS}
    return frozenset(days) or frozenset(range(1, 8))


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    days: list[CalendarDay]

    @classmethod
    def build(cls, end: date, days: int) -> "Window":
        start = end - timedelta(days=days - 1)
        return cls(start, end, mex_calendar.build(start, end))

    @property
    def length(self) -> int:
        return len(self.days)


@dataclass
class Dataset:
    """Raw rows keyed by table name; each value is the list of string cells in file order."""

    tables: dict[str, list[list[str]]] = field(default_factory=dict)
    window: Window | None = None

    def add(self, table: str, row: list[str]) -> None:
        self.tables.setdefault(table, []).append(row)


# --------------------------------------------------------------------------- promotions


@dataclass(frozen=True)
class ActivePromo:
    """A catalogue promotion resolved to real dates, so the writers and the demand model share one shape."""

    promo_id: str
    promo_name: str
    promo_type: str
    start: date
    end: date
    discount_pct: float
    department: str
    category: str | None
    region_scope: str
    expected_uplift_pct: float


def build_promotions(window: Window) -> list[ActivePromo]:
    """Resolve the catalogue's offsets to real dates inside the window.

    The catalogue is written for a 365-day history. A shorter window (the tests generate one) scales the offsets
    proportionally, so the same promotions stay inside the history and every department keeps its promo history.
    """
    scale = min(1.0, window.length / 365.0)
    out = []
    for p in catalog.PROMOTIONS:
        if p.start_from_end is not None:
            start = window.end + timedelta(days=p.start_from_end)
            end = window.end + timedelta(days=p.end_from_end or 0)
        else:
            start = window.start + timedelta(days=round((p.start_day or 0) * scale))
            end = window.start + timedelta(days=round((p.end_day or 0) * scale))
            end = min(window.end, max(start, end))
        out.append(ActivePromo(p.promo_id, p.promo_name, p.promo_type, start, end, p.discount_pct, p.department,
                               p.category, p.region_scope, p.expected_uplift_pct))
    return out


# --------------------------------------------------------------------------- demand model


def _dow_mean(store: Store) -> float:
    return sum(store.weekday) / 7.0


def _temp_factor(product: Product, temp_max: float) -> float:
    return 1.0 + product.winter_boost * max(0.0, (TEMP_PIVOT_C - temp_max) / 10.0) \
        + product.summer_boost * max(0.0, (temp_max - TEMP_PIVOT_C - 3.0) / 10.0)


def _holiday_factor(day: CalendarDay) -> float:
    if not day.is_holiday:
        return 1.0
    return HOLIDAY_DAMPENERS.get(day.holiday_name or "", HOLIDAY_FACTOR)


def _promo_active(promos: list[ActivePromo], site_region: str, day: date, product: Product) -> ActivePromo | None:
    """Best (largest discount) promotion covering this store-day and SKU, if any."""
    best = None
    for p in promos:
        if not (p.start <= day <= p.end):
            continue
        if p.department != product.department:
            continue
        if p.category and p.category != product.category:
            continue
        if p.region_scope.upper() != "ALL" and p.region_scope != site_region:
            continue
        if best is None or p.discount_pct > best.discount_pct:
            best = p
    return best


def _promo_uptake(promo: ActivePromo | None) -> tuple[float, float]:
    """(demand multiplier, discount fraction) of a promotion for one SKU."""
    if promo is None:
        return 1.0, 0.0
    lift = 1.0 + promo.expected_uplift_pct / 100.0 * 0.55  # the demo company never gets the full expected lift
    return lift, promo.discount_pct / 100.0


# --------------------------------------------------------------------------- prices


@dataclass(frozen=True)
class PriceWindow:
    price_id: str
    store_id: str
    sku: str
    unit_price_cents: int
    effective_from: date
    effective_to: date | None


def build_prices(window: Window, stores: tuple[Store, ...]) -> dict[tuple[str, str], list[PriceWindow]]:
    """One open window per store-SKU, plus a mid-year list-price increase for the coffee line."""
    out: dict[tuple[str, str], list[PriceWindow]] = {}
    first_day = window.start - timedelta(days=45)  # the list price predates the window
    step = window.start + timedelta(days=catalog.PRICE_INCREASE_DAY)
    for store in stores:
        opened = catalog.opened_date(store, window.end)
        start = opened or first_day
        for product in catalog.PRODUCTS:
            if store.format not in product.channels:
                continue
            windows = []
            if product.category == "Coffee & Tea" and start < step < window.end:
                windows.append(PriceWindow(f"PRC-{store.store_id}-{product.sku}-A", store.store_id, product.sku,
                                           product.list_price_cents, start, step - timedelta(days=1)))
                windows.append(PriceWindow(f"PRC-{store.store_id}-{product.sku}-B", store.store_id, product.sku,
                                           product.list_price_cents + catalog.PRICE_INCREASE_CENTS, step, None))
            if not windows:
                windows.append(PriceWindow(f"PRC-{store.store_id}-{product.sku}", store.store_id, product.sku,
                                           product.list_price_cents, start, None))
            out[(store.store_id, product.sku)] = windows
    return out


def price_on(windows: list[PriceWindow], day: date) -> int | None:
    for w in windows:
        if w.effective_from <= day and (w.effective_to is None or day <= w.effective_to):
            return w.unit_price_cents
    return None


# --------------------------------------------------------------------------- simulation


@dataclass
class Lot:
    """Stock received on one day (lot ages are what makes expiry and the FIFO readings work)."""

    received_index: int
    qty: int


@dataclass(frozen=True)
class OpenDay:
    day: CalendarDay
    weather: wx.WeatherDay


@dataclass(frozen=True)
class Order:
    """One purchase-order line the company placed: (store, supplier, sku) for a delivery date."""

    store_id: str
    supplier_id: str
    sku: str
    delivery: date
    qty: int
    unit_cost_cents: int
    received: bool


class Simulator:
    def __init__(self, window: Window, seed: int, n_stores: int = 12) -> None:
        self.window = window
        self.seed = seed
        self.stores = catalog.stores(n_stores)
        self.site_by_id = {s.site_id: s for s in catalog.SITES}
        self.weather = wx.build(window.days, catalog.SITES, seed)
        self.weather_by_key = {(w.site_id, w.day.date): w for w in self.weather}
        self.prices = build_prices(window, self.stores)
        self.promos = build_promotions(window)
        self.supplier_by_id = {s.supplier_id: s for s in catalog.SUPPLIERS}
        self.data = Dataset(window=window)
        self._orders: list[Order] = []
        self._po_counter = 0

    # -- helpers -------------------------------------------------------------
    def _closure_days(self, store: Store) -> set[date]:
        out: set[date] = set()
        for store_id, days_before_end, length, _reason in catalog.TEMP_CLOSURES:
            if store_id != store.store_id:
                continue
            first = self.window.end - timedelta(days=days_before_end)
            out.update(first + timedelta(days=i) for i in range(length))
        return out

    def _open_days(self, store: Store) -> list[OpenDay]:
        opened = catalog.opened_date(store, self.window.end)
        closed = self._closure_days(store)
        out = []
        for day in self.window.days:
            if opened is not None and day.date < opened:
                continue
            if day.date in closed:
                continue
            out.append(OpenDay(day, self.weather_by_key[(store.site_id, day.date)]))
        return out

    def _store_day_factor(self, store: Store, od: OpenDay) -> float:
        """Everything that scales the whole store-day (traffic, season, weekday, holiday, school, rain)."""
        site = self.site_by_id[store.site_id]
        f = store.traffic * site.traffic_tier
        f *= store.weekday[od.day.date.weekday()] / _dow_mean(store)
        f *= MONTH_FACTOR[od.day.month_index]
        f *= _holiday_factor(od.day)
        if od.day.is_school_break:
            f *= store.school_break_factor
        if od.weather.is_wet:
            f *= store.rain_factor * RAIN_CONVERSION_LOSS
        return f

    def _mean_demand(self, store: Store, site_region: str, od: OpenDay, product: Product) -> float:
        base = product.base_units * self._store_day_factor(store, od)
        base *= _temp_factor(product, od.weather.temp_max_c)
        lift, _disc = _promo_uptake(_promo_active(self.promos, site_region, od.day.date, product))
        return max(0.05, base * lift)

    # -- main ----------------------------------------------------------------
    def run(self) -> Dataset:
        self._sites_and_stores()
        self._calendar()
        self._weather()
        self._products()
        self._barcodes()
        self._suppliers()
        self._store_closures()
        self._prices()
        self._promotions()
        sales: list[list[str]] = []
        inventory: list[list[str]] = []
        kpis: list[list[str]] = []
        for store in self.stores:
            s, i, k = self._simulate_store(store)
            sales.extend(s)
            inventory.extend(i)
            kpis.extend(k)
        self.data.tables["sales_daily"] = sales
        self.data.tables["inventory_daily"] = inventory
        self.data.tables["store_daily_kpis"] = kpis
        self._orphan_sales()
        self._purchase_orders()
        self._sort_rows()
        return self.data

    # -- dimensions ----------------------------------------------------------
    def _sites_and_stores(self) -> None:
        for site in catalog.SITES:
            self.data.add("sites", [site.site_id, site.site_name, site.site_type, site.region,
                                    f"{site.traffic_tier:.2f}"])
        for store in self.stores:
            opened = catalog.opened_date(store, self.window.end)
            self.data.add("stores", [
                store.store_id, store.site_id, store.store_name, store.format, store.operator_type,
                store.opening_time, store.closing_time,
                (opened or (self.window.start - timedelta(days=900))).isoformat(), "", str(store.sqft), str(store.seats),
            ])

    def _calendar(self) -> None:
        for d in self.window.days:
            self.data.add("calendar", [
                d.date.isoformat(), d.day_of_week, str(d.iso_week), str(d.month), str(d.year), str(d.quarter_idx),
                "1" if d.is_weekend else "0", "1" if d.is_holiday else "0", d.holiday_name or "",
                "1" if d.is_school_break else "0",
            ])

    def _weather(self) -> None:
        for w in self.weather:
            self.data.add("weather_daily", [w.site_id, w.day.date.isoformat(), f"{w.temp_max_c:.1f}",
                                            f"{w.temp_min_c:.1f}", f"{w.precip_mm:.1f}"])

    def _products(self) -> None:
        launch = (self.window.start - timedelta(days=400)).isoformat()
        for p in catalog.PRODUCTS:
            self.data.add("products", [
                p.sku, p.product_name, p.department, p.category, p.subcategory, p.brand, p.supplier_id,
                money(p.unit_cost_cents / 100), money(p.list_price_cents / 100), str(p.case_size),
                str(p.shelf_life_days), "1" if p.is_perishable else "0", p.storage_type, "1",
                "1" if p.is_seasonal else "0", launch, "", "Active",
            ])

    def _barcodes(self) -> None:
        for i, p in enumerate(catalog.PRODUCTS, start=1):
            self.data.add("product_barcodes", [f"75010419{i:05d}", p.sku, "EAN13"])

    def _suppliers(self) -> None:
        for s in catalog.SUPPLIERS:
            self.data.add("suppliers", [
                s.supplier_id, s.supplier_name, s.category_focus, str(s.lead_time_days), f"{s.fill_rate:.2f}",
                f"{s.on_time_rate:.2f}", money(s.min_order_value), s.delivery_days,
            ])

    def _store_closures(self) -> None:
        known = {s.store_id for s in self.stores}
        for store_id, days_before_end, length, reason in catalog.TEMP_CLOSURES:
            if store_id not in known:
                continue
            first = self.window.end - timedelta(days=days_before_end)
            self.data.add("store_closures", [store_id, first.isoformat(),
                                             (first + timedelta(days=length - 1)).isoformat(), reason])

    def _prices(self) -> None:
        updated = (self.window.start - timedelta(days=45)).isoformat()
        for (store_id, _sku), windows in sorted(self.prices.items()):
            for w in windows:
                self.data.add("prices", [
                    w.price_id, store_id, w.sku, money(w.unit_price_cents / 100), "USD", w.effective_from.isoformat(),
                    w.effective_to.isoformat() if w.effective_to else "", "STANDARD", updated,
                ])

    def _promotions(self) -> None:
        for p in self.promos:
            self.data.add("promotions", [
                p.promo_id, p.promo_name, p.promo_type, p.start.isoformat(), p.end.isoformat(),
                f"{p.discount_pct:g}", p.department, p.category or "", p.region_scope,
                f"{p.expected_uplift_pct:g}",
            ])

    # -- facts ---------------------------------------------------------------
    def _simulate_store(self, store: Store) -> tuple[list[list[str]], list[list[str]], list[list[str]]]:
        """Demand -> stock -> sales/inventory/order lines for one store, plus its KPI rows."""
        open_days = self._open_days(store)
        site = self.site_by_id[store.site_id]
        if not open_days:
            return [], [], []
        delivery_days = {s.supplier_id: {od.day.date for od in open_days
                                         if od.day.date.isoweekday() in parse_delivery_days(s.delivery_days)}
                         for s in catalog.SUPPLIERS}
        stories = [s for s in catalog.STORIES if s.store_id == store.store_id]
        late = [x for x in catalog.LATE_POS if x[0] == store.store_id]
        sales: list[list[str]] = []
        inventory: list[list[str]] = []
        for product in catalog.PRODUCTS:
            if store.format not in product.channels:
                continue
            s, i = self._simulate_series(store, site.region, open_days, delivery_days, product, stories, late)
            sales.extend(s)
            inventory.extend(i)
        return sales, inventory, self._kpi_rows(store, sales, open_days)

    def _simulate_series(self, store: Store, site_region: str, open_days: list[OpenDay],
                         delivery_days: dict[str, set[date]], product: Product,
                         stories: list[catalog.Story], late: list[tuple]) -> tuple[list[list[str]], list[list[str]]]:
        rng = random.Random(f"{self.seed}:{store.store_id}:{product.sku}")
        price_windows = self.prices[(store.store_id, product.sku)]
        shelf_life = max(1, product.shelf_life_days)
        deliveries = delivery_days[product.supplier_id]
        sales: list[list[str]] = []
        inventory: list[list[str]] = []
        # First day starts with a plausible on-hand stock: no artificial cold start.
        seed_qty = max(product.case_size,
                       _order_qty(self._cycle_cover(store, site_region, open_days, 0, product) * 0.6, product))
        lots: list[Lot] = [Lot(-1, seed_qty)]
        in_transit: list[tuple[date, int]] = []  # (expected delivery date, qty) of the lines in flight
        for i, od in enumerate(open_days):
            d = od.day.date
            unit_price_cents = price_on(price_windows, d) or product.list_price_cents
            received = 0
            if d in deliveries:
                cover = self._cycle_cover(store, site_region, open_days, i, product)
                mult = self._story_multiplier(stories, product, d)
                target = cover * ORDER_COVER
                if mult > 1.0:  # flood story: the store keeps ordering a multiple of the cover regardless of stock
                    qty = _order_qty(target * mult, product)
                else:  # normal (or starved) order: top the shelf up to the cover, then scale by the story
                    on_hand = sum(lot.qty for lot in lots)
                    qty = _order_qty(max(0.0, target - on_hand) * mult, product)
                if self._suppressed_receipt(late, product, d) is not None:
                    qty = 0  # the order was placed but never arrives (late delivery story)
                if qty > 0:
                    received = qty
                    lots.append(Lot(i, qty))
                    self._orders.append(Order(store.store_id, product.supplier_id, product.sku, d, qty,
                                              product.unit_cost_cents, True))
                    in_transit.append((d, qty))
            in_transit = [(eta, q) for eta, q in in_transit if eta > d]
            stock = sum(lot.qty for lot in lots)
            # lots that reached the end of their shelf life are written off (merma)
            expired, kept = 0, []
            for lot in lots:
                if i - lot.received_index >= shelf_life:
                    expired += lot.qty
                else:
                    kept.append(lot)
            lots = kept
            # demand draw, capped by what is on the shelf (the rest is a stockout)
            mean = self._mean_demand(store, site_region, od, product)
            draw = max(0, int(round(mean * math.exp(rng.gauss(0.0, 0.22)))))
            sold = min(draw, sum(lot.qty for lot in lots))
            stockout_hours = 0.0
            if draw > sold:
                stockout_hours = round(store.open_hours * max(0.15, 1.0 - sold / max(draw, 1)), 2)
            # A refund is netted inside the day's row: the ETL keeps one row per (date, store, SKU), so a separate
            # negative row would be dropped as a duplicate and break the KPI reconciliation.
            if sold >= RETURN_MIN_DAY_UNITS and rng.random() < RETURN_PROBABILITY:
                sold -= REFUND_UNITS
            left = sold
            remaining: list[Lot] = []
            for lot in lots:  # FIFO
                take = min(left, lot.qty)
                lot.qty -= take
                left -= take
                if lot.qty > 0:
                    remaining.append(lot)
            lots = remaining
            stock = sum(lot.qty for lot in lots)
            damaged = 1 if (sold > 0 and stock > 0 and rng.random() < DAMAGE_PROBABILITY) else 0
            if damaged:  # damage comes out of the newest lot
                lots[-1].qty -= damaged
                lots = [lot for lot in lots if lot.qty > 0]
            stock = sum(lot.qty for lot in lots)
            opening = stock + sold + expired + damaged - received
            on_order = sum(q for _eta, q in in_transit)
            inventory.append([
                d.isoformat(), store.store_id, product.sku, str(opening), str(received), str(sold), str(expired),
                str(damaged), str(stock), str(on_order), f"{stockout_hours:g}" if stockout_hours else "0",
            ])
            # --- money: promotions, list price, refunds
            promo = _promo_active(self.promos, site_region, d, product)
            _lift, disc_pct = _promo_uptake(promo)
            unit_price = unit_price_cents / 100.0
            if sold == 0:
                continue
            gross = round(sold * unit_price, MONEY)
            discount = round(gross * disc_pct, MONEY)
            net = round(gross - discount, MONEY)
            sales.append([d.isoformat(), store.store_id, self._sales_sku(store, product), str(sold),
                          money(unit_price), money(gross), money(discount), money(net),
                          promo.promo_id if promo is not None else ""])
        self._order_in_transit(store, site_region, open_days, product, stories, lots)
        return sales, inventory

    def _order_in_transit(self, store: Store, site_region: str, open_days: list[OpenDay], product: Product,
                          stories: list[catalog.Story], lots: list["Lot"]) -> None:
        """The order placed on the window's last day for the next delivery, still open at the end of the data.

        Only when that order date falls inside the window (next delivery - lead <= window end); an under-ordering
        story still active on the last day scales it down, so its stockout stays visible."""
        if not open_days:
            return
        supplier = self.supplier_by_id[product.supplier_id]
        weekdays = parse_delivery_days(supplier.delivery_days)
        end = self.window.end
        nxt = end + timedelta(days=1)
        while nxt.isoweekday() not in weekdays:
            nxt += timedelta(days=1)
        if nxt - timedelta(days=supplier.lead_time_days) > end:
            return  # that order is placed after the data ends
        mean = self._mean_demand(store, site_region, open_days[-1], product)
        closing = sum(lot.qty for lot in lots)
        mult = min(1.0, self._story_multiplier(stories, product, end))
        qty = _order_qty(max(0.0, mean * IN_TRANSIT_COVER - closing) * mult, product)
        if qty > 0:
            self._orders.append(Order(store.store_id, product.supplier_id, product.sku, nxt, qty,
                                      product.unit_cost_cents, False))

    def _sales_sku(self, store: Store, product: Product) -> str:
        """Alert 9: one store writes the SKU without the dash; the ETL normalises the key."""
        store_id, sku, variant = catalog.SKU_KEY_VARIANT
        if store.store_id == store_id and product.sku == sku:
            return variant
        return product.sku

    def _story_multiplier(self, stories: list[catalog.Story], product: Product, d: date) -> float:
        mult = 1.0
        for s in stories:
            if s.sku != product.sku:
                continue
            first = self.window.end - timedelta(days=s.start_offset)
            last = self.window.end - timedelta(days=s.end_offset)
            if first <= d <= last:
                mult *= s.receipt_mult
        return mult

    def _suppressed_receipt(self, late: list[tuple], product: Product, d: date) -> tuple[int, int] | None:
        """(qty, cost_cents) of a line that was ordered but never arrived, for the given expected date."""
        for _store, sup_id, sku, days_late, qty, cost in late:
            if product.sku == sku and product.supplier_id == sup_id and self.window.end - timedelta(days=days_late) == d:
                return qty, cost
        return None

    def _cycle_cover(self, store: Store, site_region: str, open_days: list[OpenDay], start: int,
                     product: Product) -> float:
        """Expected demand the goods received on day ``start`` have to cover: that day, plus the days after it
        up to (excluding) the next delivery of the same supplier, whose own reception covers them."""
        weekdays = parse_delivery_days(self.supplier_by_id[product.supplier_id].delivery_days)
        total = self._mean_demand(store, site_region, open_days[start], product)
        for later in open_days[start + 1:start + 15]:
            if later.day.date.isoweekday() in weekdays:
                break
            total += self._mean_demand(store, site_region, later, product)
        return total

    def _kpi_rows(self, store: Store, sales: list[list[str]], open_days: list[OpenDay]) -> list[list[str]]:
        """The KPI oracle of each open store-day, reconciled with the sales written for it."""
        # The KPI oracle sums the money of the sales the ETL keeps, one row per (date, store, SKU): the alert-9 key
        # variant is the same product under a different spelling, while the unknown codes are dropped (SD03) and so
        # never reach the KPI totals.
        orphans = {sku for _store, sku, *_rest in catalog.ORPHAN_ROWS}
        net: dict[date, float] = {}
        units: dict[date, int] = {}
        for row in sales:
            if row[2] in orphans:
                continue
            d = date.fromisoformat(row[0])
            net[d] = round(net.get(d, 0.0) + float(row[7]), MONEY)
            units[d] = units.get(d, 0) + int(row[3])
        staff_base = STAFF_PER_COUNTER[store.format]
        conversion = CONVERSION[store.format]
        rows = []
        for od in open_days:
            d = od.day.date
            store_net = round(net.get(d, 0.0), MONEY)
            store_units = units.get(d, 0)
            transactions = max(0, int(round(store_units / UNITS_PER_TICKET))) if store_units > 0 else 0
            if store_units > 0:
                transactions = min(transactions, store_units) or 1
            footfall = int(round(transactions / conversion)) if transactions else 0
            staff_hours = round(store.open_hours * (staff_base + 0.4 * math.sin(d.toordinal() / 3.0)), 1)
            rows.append([
                store.store_id, d.isoformat(), str(max(footfall, transactions)), str(transactions), str(store_units),
                money(store_net), f"{staff_hours:.1f}", f"{store.open_hours:.1f}",
            ])
        return rows

    def _orphan_sales(self) -> None:
        """Raw sales under codes that are not in the product master (alert 9, the orphan side)."""
        rows = self.data.tables["sales_daily"]
        known = {s.store_id for s in self.stores}
        for store_id, sku, occurrences, units, price_cents in catalog.ORPHAN_ROWS:
            if store_id not in known:
                continue
            rng = random.Random(f"{self.seed}:orphan:{store_id}:{sku}")
            unit_price = price_cents / 100.0
            for _ in range(occurrences):
                d = self.window.start + timedelta(days=rng.randrange(self.window.length))
                gross = round(units * unit_price, MONEY)
                rows.append([d.isoformat(), store_id, sku, str(units), money(unit_price), money(gross), "0.00",
                             money(gross), ""])

    def _purchase_orders(self) -> None:
        """One PO per (store, supplier, order date), with the SKU lines that supplier delivers that day."""
        lines: dict[tuple[str, str, date], list[Order]] = {}
        known = {s.store_id for s in self.stores}
        for order in self._orders:
            if order.store_id not in known:
                continue
            order_date = order.delivery - timedelta(days=self.supplier_by_id[order.supplier_id].lead_time_days)
            lines.setdefault((order.store_id, order.supplier_id, order_date), []).append(order)
        # the late purchase orders: placed, past their expected date, still not received
        for store_id, sup_id, sku, days_late, qty, cost_cents in catalog.LATE_POS:
            if store_id not in known or sku not in catalog.PRODUCTS_BY_SKU:
                continue
            expected = self.window.end - timedelta(days=days_late)
            order_date = expected - timedelta(days=self.supplier_by_id[sup_id].lead_time_days)
            lines.setdefault((store_id, sup_id, order_date), []).append(
                Order(store_id, sup_id, sku, expected, qty, cost_cents, False))
        rows = []
        for (store_id, sup_id, order_date), orders in sorted(lines.items(), key=lambda kv: (kv[0][2], kv[0][0],
                                                                                           kv[0][1])):
            self._po_counter += 1
            po_id = f"PO-{order_date.year}-{self._po_counter:06d}"
            for order in sorted(orders, key=lambda o: (o.delivery, o.sku)):
                rows.append([
                    po_id, store_id, sup_id, order.sku, order_date.isoformat(), order.delivery.isoformat(),
                    order.delivery.isoformat() if order.received else "", str(order.qty),
                    str(order.qty) if order.received else "0", money(order.unit_cost_cents / 100),
                    "Delivered" if order.received else "In transit",
                ])
        self.data.tables["purchase_orders"] = rows

    def _sort_rows(self) -> None:
        order = {
            "sales_daily": (0, 1, 2),
            "inventory_daily": (0, 1, 2),
            "purchase_orders": (4, 0, 3),
            "store_daily_kpis": (1, 0),
            "weather_daily": (0, 1),
            "prices": (1, 2, 5),
        }
        for table, cols in order.items():
            rows = self.data.tables.get(table)
            if rows:
                rows.sort(key=lambda r, c=cols: tuple(r[i] for i in c))


def _order_qty(qty: float, product: Product) -> int:
    """Order quantity: whole cases for shelf-stable goods; fresh daily items arrive in exact counts."""
    if qty <= 0:
        return 0
    if product.shelf_life_days <= 1:
        return max(1, int(round(qty)))
    return max(1, math.ceil(qty / product.case_size - 1e-9)) * product.case_size
