"""Static catalogue of the synthetic demo company.

Every value here is a design input of the demo dataset: 12 Mexican stores over 10 sites, 30 SKUs with
Spanish names sold in USD, 5 suppliers and 18 promotions (at least three per department, so the promo
analysis has history). Dates that must move with the deploy day -- the recently opened store, the
temporary closure, the promotion that is running at the end of the window -- are expressed as offsets
from the window end, so a newer deploy keeps the stories near "today".
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# --------------------------------------------------------------------------- sites
# Currency is USD everywhere (the app normalises USD only); names are Mexican and in Spanish.
# `site_type` and `format` keep the vocabulary the backend and the PWA already use.
# `traffic_tier` is the chain-relative footfall multiplier of the site.


@dataclass(frozen=True)
class Site:
    site_id: str
    site_name: str
    site_type: str
    region: str
    city: str
    traffic_tier: float
    climate: str


SITES = (
    Site("ST01", "Aeropuerto Benito Juárez", "Airport", "Ciudad de México", "Ciudad de México", 1.9, "cdmx"),
    Site("ST02", "Plaza Satélite", "Mall", "Estado de México", "Naucalpan", 1.6, "cdmx"),
    Site("ST03", "Galerías Guadalajara", "Mall", "Jalisco", "Guadalajara", 1.4, "gdl"),
    Site("ST04", "Macroplaza Monterrey", "Mall", "Nuevo León", "Monterrey", 1.3, "mty"),
    Site("ST05", "Ciudad Universitaria", "University", "Ciudad de México", "Ciudad de México", 1.1, "cdmx"),
    Site("ST06", "Hospital General de México", "Hospital", "Ciudad de México", "Ciudad de México", 0.9, "cdmx"),
    Site("ST07", "Metro Insurgentes", "Metro", "Ciudad de México", "Ciudad de México", 2.2, "cdmx"),
    Site("ST08", "Torre Reforma", "Office", "Ciudad de México", "Ciudad de México", 1.0, "cdmx"),
    Site("ST09", "Plaza Dorada Puebla", "Mall", "Puebla", "Puebla", 1.2, "pue"),
    Site("ST10", "Paseo Montejo", "Mall", "Yucatán", "Mérida", 1.15, "mid"),
)

# --------------------------------------------------------------------------- stores
# Each store has a personality: traffic level, weekday profile (Mon..Sun multipliers), opening hours
# and -- for two of them -- a lifecycle story (just opened / temporary closure, see STORY below).


@dataclass(frozen=True)
class Store:
    store_id: str
    site_id: str
    store_name: str
    format: str
    operator_type: str
    opening_time: str
    closing_time: str
    sqft: int
    seats: int
    traffic: float
    weekday: tuple[float, float, float, float, float, float, float]
    opened_offset_days: int | None = None  # opened_date = window end - offset (a store that opened recently)
    school_break_factor: float = 1.18  # multiplier while school is out (universities empty out)
    rain_factor: float = 0.92  # multiplier on rainy days (covered sites barely notice)

    @property
    def open_hours(self) -> float:
        h1, m1 = (int(x) for x in self.opening_time.split(":"))
        h2, m2 = (int(x) for x in self.closing_time.split(":"))
        return round((h2 * 60 + m2 - h1 * 60 - m1) / 60.0, 1)


STORES = (
    Store("S001", "ST01", "Sucursal Aeropuerto CDMX", "Full Counter", "Owned F&B", "05:00", "22:00", 320, 45, 1.55,
          (1.25, 1.20, 1.20, 1.25, 1.30, 0.75, 0.70), rain_factor=0.98),
    Store("S002", "ST01", "Café Aeropuerto T2", "Express Kiosk", "Concession", "04:30", "22:30", 90, 8, 1.05,
          (1.20, 1.15, 1.15, 1.20, 1.25, 0.80, 0.75), rain_factor=0.98),
    Store("S003", "ST02", "Sucursal Plaza Satélite", "Full Counter", "Owned F&B", "10:00", "21:00", 300, 52, 1.45,
          (0.75, 0.80, 0.85, 0.90, 1.10, 1.45, 1.35)),
    Store("S004", "ST02", "Kiosco Plaza Satélite", "Express Kiosk", "Owned F&B", "10:00", "21:00", 70, 6, 1.00,
          (0.80, 0.80, 0.85, 0.90, 1.05, 1.40, 1.30)),
    Store("S005", "ST03", "Sucursal Galerías Guadalajara", "Full Counter", "Concession", "09:00", "21:00", 340, 60,
          1.40, (0.85, 0.90, 0.95, 1.00, 1.15, 1.35, 1.25)),
    Store("S006", "ST04", "Sucursal Macroplaza Monterrey", "Shop-in-Shop", "Concession", "08:00", "20:00", 160, 18,
          1.15, (0.90, 0.85, 0.95, 1.05, 1.20, 1.30, 1.20), opened_offset_days=140),
    Store("S007", "ST05", "Sucursal Universidad Nacional", "Shop-in-Shop", "Owned F&B", "07:00", "19:00", 150, 24,
          1.10, (1.25, 1.30, 1.25, 1.20, 1.10, 0.35, 0.30), school_break_factor=0.45, rain_factor=0.85),
    Store("S008", "ST06", "Sucursal Hospital General", "Express Kiosk", "Concession", "06:00", "20:00", 80, 10, 0.80,
          (1.05, 1.05, 1.00, 1.00, 1.00, 0.95, 0.95), rain_factor=0.95),
    Store("S009", "ST07", "Sucursal Metro Insurgentes", "Express Kiosk", "Owned F&B", "05:00", "23:00", 60, 0, 2.30,
          (1.10, 1.10, 1.05, 1.05, 1.15, 0.90, 0.85), rain_factor=1.05),
    Store("S010", "ST08", "Sucursal Torre Reforma", "Shop-in-Shop", "Concession", "06:30", "18:00", 130, 16, 1.00,
          (1.20, 1.25, 1.20, 1.15, 1.00, 0.15, 0.10), school_break_factor=0.80),
    Store("S011", "ST09", "Sucursal Plaza Dorada Puebla", "Full Counter", "Owned F&B", "09:00", "21:00", 290, 44, 1.20,
          (0.85, 0.90, 0.95, 1.00, 1.15, 1.40, 1.30)),
    Store("S012", "ST10", "Sucursal Paseo Montejo Mérida", "Full Counter", "Concession", "08:00", "22:00", 260, 38, 1.25,
          (0.90, 0.90, 0.95, 1.00, 1.15, 1.35, 1.30)),
)

# (store_id, first day = window end - days_before_end, length in days, reason)
TEMP_CLOSURES = (("S011", 38, 10, "Remodelación de la sucursal"),)

# --------------------------------------------------------------------------- suppliers


@dataclass(frozen=True)
class Supplier:
    supplier_id: str
    supplier_name: str
    category_focus: str
    lead_time_days: int
    fill_rate: float
    on_time_rate: float
    min_order_value: float
    delivery_days: str


SUPPLIERS = (
    Supplier("SUP01", "Panificadora La Espiga", "Bakery", 1, 0.96, 0.94, 120.0, "Daily"),
    Supplier("SUP02", "Tostadores del Valle", "Beverage", 1, 0.94, 0.91, 180.0, "Daily"),
    Supplier("SUP03", "Cocina Don Chuy", "Food", 1, 0.92, 0.88, 200.0, "Daily"),
    Supplier("SUP04", "Bebidas del Bajío", "Beverage", 2, 0.95, 0.93, 150.0, "Tue/Fri"),
    Supplier("SUP05", "Distribuidora del Centro", "Grab&Go", 1, 0.90, 0.86, 140.0, "Daily"),
)

# --------------------------------------------------------------------------- products
# Prices are USD (the app normalises USD only). `base_units` is the units/day of an average month in a
# store of traffic 1.0; `channels` lists the store formats that carry the SKU.

ALL_CHANNELS = ("Full Counter", "Express Kiosk", "Shop-in-Shop")


@dataclass(frozen=True)
class Product:
    sku: str
    product_name: str
    department: str
    category: str
    subcategory: str
    brand: str
    supplier_id: str
    unit_cost_cents: int
    list_price_cents: int
    case_size: int
    shelf_life_days: int
    is_perishable: bool
    storage_type: str
    base_units: float
    channels: tuple[str, ...] = ALL_CHANNELS
    is_seasonal: bool = False
    winter_boost: float = 0.0
    summer_boost: float = 0.0


PRODUCTS = (
    # --- Bakery ---------------------------------------------------------------
    Product("SKU-100001", "Dona glaseada", "Bakery", "Bakery", "Donas", "La Espiga", "SUP01", 55, 180, 12, 1, True,
            "Ambient", 20.0),
    Product("SKU-100002", "Dona de chocolate", "Bakery", "Bakery", "Donas", "La Espiga", "SUP01", 65, 210, 12, 1, True,
            "Ambient", 12.0),
    Product("SKU-100003", "Concha de vainilla", "Bakery", "Bakery", "Pan dulce", "La Espiga", "SUP01", 60, 190, 12, 2,
            True, "Ambient", 14.0),
    Product("SKU-100004", "Concha de chocolate", "Bakery", "Bakery", "Pan dulce", "La Espiga", "SUP01", 60, 190, 12, 2,
            True, "Ambient", 10.0),
    Product("SKU-100005", "Croissant de mantequilla", "Bakery", "Bakery", "Hojaldre", "La Espiga", "SUP01", 85, 240, 10,
            2, True, "Ambient", 9.0),
    Product("SKU-100006", "Cuernito relleno de jamón", "Bakery", "Bakery", "Hojaldre", "La Espiga", "SUP01", 120, 320, 8,
            2, True, "Ambient", 6.0),
    Product("SKU-100008", "Oreja de azúcar", "Bakery", "Bakery", "Hojaldre", "La Espiga", "SUP01", 50, 170, 12, 3, True,
            "Ambient", 7.0),
    Product("SKU-100009", "Pan de elote", "Bakery", "Bakery", "Pan de temporada", "La Espiga", "SUP01", 70, 220, 10, 2,
            True, "Ambient", 6.0, winter_boost=0.25),
    Product("SKU-100010", "Rosca de reyes", "Bakery", "Bakery", "Pan de temporada", "La Espiga", "SUP01", 240, 650, 6, 2,
            True, "Ambient", 1.2, ("Full Counter", "Shop-in-Shop"), is_seasonal=True),
    Product("SKU-100027", "Queque de plátano", "Bakery", "Bakery", "Repostería", "La Espiga", "SUP01", 80, 260, 8, 4,
            True, "Ambient", 5.0),
    # --- Beverage -------------------------------------------------------------
    Product("SKU-100011", "Café americano", "Beverage", "Coffee & Tea", "Café caliente", "Café del Valle", "SUP02", 45,
            250, 1, 3, True, "Ambient", 30.0),
    Product("SKU-100012", "Capuchino", "Beverage", "Coffee & Tea", "Café caliente", "Café del Valle", "SUP02", 62, 320, 1,
            3, True, "Ambient", 16.0),
    Product("SKU-100013", "Café de olla", "Beverage", "Coffee & Tea", "Café caliente", "Café del Valle", "SUP02", 50, 280,
            1, 3, True, "Ambient", 8.0, winter_boost=0.35),
    Product("SKU-100014", "Té chai latte", "Beverage", "Coffee & Tea", "Café caliente", "Café del Valle", "SUP02", 70,
            340, 1, 3, True, "Ambient", 6.0, ("Full Counter", "Shop-in-Shop"), winter_boost=0.30),
    Product("SKU-100015", "Chocolate caliente", "Beverage", "Coffee & Tea", "Café caliente", "Café del Valle", "SUP02",
            65, 300, 1, 3, True, "Ambient", 7.0, winter_boost=0.40),
    Product("SKU-100016", "Café frío de temporada", "Beverage", "Coffee & Tea", "Café frío", "Café del Valle", "SUP02", 75,
            350, 1, 3, True, "Chilled", 11.0, summer_boost=0.45),
    Product("SKU-100017", "Agua fresca de jamaica", "Beverage", "Specialty Bev", "Aguas frescas", "Aguas del Valle",
            "SUP04", 40, 220, 6, 2, True, "Chilled", 9.0, summer_boost=0.35),
    Product("SKU-100018", "Agua fresca de horchata", "Beverage", "Specialty Bev", "Aguas frescas", "Aguas del Valle",
            "SUP04", 40, 220, 6, 2, True, "Chilled", 9.0, summer_boost=0.35),
    Product("SKU-100019", "Refresco embotellado", "Beverage", "Packaged Bev", "Refrescos", "Bebidas del Bajío", "SUP04",
            85, 200, 24, 180, False, "Ambient", 8.0, summer_boost=0.20),
    Product("SKU-100020", "Jugo de naranja", "Beverage", "Packaged Bev", "Jugos", "Aguas del Valle", "SUP04", 105, 280,
            6, 7, True, "Chilled", 12.0),
    # --- Food ----------------------------------------------------------------
    Product("SKU-100007", "Sándwich de pavo y queso", "Food", "Sandwiches", "Sándwiches", "Cocina Don Chuy", "SUP03", 210,
            540, 6, 2, True, "Chilled", 9.0),
    Product("SKU-100021", "Sándwich de pierna", "Food", "Sandwiches", "Sándwiches", "Cocina Don Chuy", "SUP03", 170, 460,
            6, 2, True, "Chilled", 8.0),
    Product("SKU-100022", "Mollete de frijol", "Food", "Prepared Food", "Antojitos", "Cocina Don Chuy", "SUP03", 130, 380,
            6, 2, True, "Chilled", 6.0, ("Full Counter", "Shop-in-Shop")),
    Product("SKU-100023", "Chapata de pollo", "Food", "Sandwiches", "Sándwiches", "Cocina Don Chuy", "SUP03", 200, 520, 6,
            2, True, "Chilled", 8.0),
    Product("SKU-100024", "Ensalada César", "Food", "Prepared Food", "Ensaladas", "Cocina Don Chuy", "SUP03", 240, 580, 4,
            2, True, "Chilled", 5.0, ("Full Counter", "Shop-in-Shop")),
    Product("SKU-100025", "Bagel con queso crema", "Food", "Sandwiches", "Pan salado", "Cocina Don Chuy", "SUP03", 120,
            360, 6, 3, True, "Chilled", 6.0),
    Product("SKU-100026", "Tamal verde", "Food", "Prepared Food", "Antojitos", "Cocina Don Chuy", "SUP03", 90, 240, 8, 1,
            True, "Chilled", 10.0),
    # --- Grab&Go -------------------------------------------------------------
    Product("SKU-100028", "Yogur con granola", "Grab&Go", "Fresh", "Yogur", "Don Chuy", "SUP05", 130, 290, 6, 5, True,
            "Chilled", 7.0),
    Product("SKU-100029", "Vaso de fruta picada", "Grab&Go", "Fresh", "Frutas", "Don Chuy", "SUP05", 150, 340, 6, 2, True,
            "Chilled", 6.0),
    Product("SKU-100030", "Galleta de avena", "Grab&Go", "Snacks", "Galletas", "Don Chuy", "SUP05", 50, 160, 24, 20, False,
            "Ambient", 9.0),
)

PRODUCTS_BY_SKU = {p.sku: p for p in PRODUCTS}

# Coffee & tea drinks get one mid-year list-price update: two non-overlapping windows per store-SKU.
PRICE_INCREASE_DAY = 200  # day index inside the window
PRICE_INCREASE_CENTS = 20

# --------------------------------------------------------------------------- promotions
# At least three per department, spread across the window so the promo analysis has history. The last
# one is positioned relative to the window end (it is the promotion running at "today" in the demo).


@dataclass(frozen=True)
class Promo:
    promo_id: str
    promo_name: str
    promo_type: str
    start_day: int | None  # day offset inside the window
    end_day: int | None
    discount_pct: float
    department: str
    category: str | None
    region_scope: str
    expected_uplift_pct: float
    start_from_end: int | None = None  # alternative anchor: window end + this offset
    end_from_end: int | None = None


PROMOTIONS = (
    Promo("PR001", "Regreso a clases", "Percent Off", 2, 15, 10.0, "Beverage", "Coffee & Tea", "ALL", 18.0),
    Promo("PR003", "Café de olla de temporada", "Percent Off", 20, 34, 15.0, "Beverage", None, "ALL", 20.0),
    Promo("PR004", "Desayuno mañanero", "Bundle", 45, 58, 12.0, "Food", "Sandwiches", "ALL", 25.0),
    Promo("PR017", "Fruta fresca de la semana", "Percent Off", 60, 72, 10.0, "Grab&Go", None, "ALL", 15.0),
    Promo("PR005", "San Valentín", "Percent Off", 70, 83, 15.0, "Bakery", None, "ALL", 30.0),
    Promo("PR006", "Bebidas frías de primavera", "Percent Off", 95, 110, 10.0, "Beverage", "Coffee & Tea", "ALL", 15.0),
    Promo("PR007", "Snacks para el viaje", "Percent Off", 125, 138, 10.0, "Grab&Go", None, "ALL", 20.0),
    Promo("PR008", "Día de las Donas", "Percent Off", 150, 158, 25.0, "Bakery", "Bakery", "ALL", 60.0),
    Promo("PR009", "Verano helado", "Percent Off", 180, 200, 15.0, "Beverage", "Coffee & Tea", "ALL", 25.0),
    Promo("PR018", "Yogur y granola", "Bundle", 205, 215, 10.0, "Grab&Go", "Fresh", "ALL", 18.0),
    Promo("PR010", "Regreso a clases", "Percent Off", 225, 240, 10.0, "Food", None, "ALL", 15.0),
    Promo("PR011", "Día del Café", "Percent Off", 250, 260, 20.0, "Beverage", "Coffee & Tea", "ALL", 30.0),
    Promo("PR012", "Invierno en el Bajío", "Percent Off", 275, 288, 10.0, "Beverage", "Coffee & Tea", "Jalisco", 12.0),
    Promo("PR013", "Pan de muerto", "Percent Off", 300, 312, 15.0, "Bakery", "Bakery", "ALL", 30.0),
    Promo("PR014", "Buen Fin", "Percent Off", 320, 330, 20.0, "Food", None, "ALL", 35.0),
    Promo("PR015", "Guadalupe y Navidad", "Percent Off", 335, 350, 12.0, "Bakery", None, "ALL", 25.0),
    Promo("PR016", "Año Nuevo", "Bundle", 352, 364, 10.0, "Beverage", None, "ALL", 15.0),
    # running at "today" in the demo: unfinished at the window end, so the promo audit sees it as proposed.
    Promo("PR002", "Docena de pan dulce", "Bundle", None, None, 15.0, "Bakery", None, "ALL", 30.0,
          start_from_end=-6, end_from_end=2),
)

# --------------------------------------------------------------------------- story plants
# D5: the demo stories, all recent enough to land in the last 14-56 days of the window. Offsets are days
# before the window end; `receipt_mult` scales the order quantity generated for that store-SKU on those
# days (below 1 starves the SKU -> stockouts, above 1 floods it -> overstock, expiry and waste).


@dataclass(frozen=True)
class Story:
    store_id: str
    sku: str
    label: str
    start_offset: int  # first day = window end - start_offset
    end_offset: int  # last day = window end - end_offset
    receipt_mult: float


STORIES = (
    Story("S003", "SKU-100001", "stockout-prone donuts (under-ordered)", 45, 0, 0.45),
    Story("S009", "SKU-100026", "stockout-prone tamales (under-ordered)", 30, 0, 0.40),
    Story("S004", "SKU-100005", "overstock + expiry (merma) on croissants", 50, 0, 2.60),
    Story("S008", "SKU-100009", "overstock + expiry (merma) on pan de elote", 40, 0, 2.40),
    Story("S006", "SKU-100002", "stockout-prone donuts (under-ordered)", 35, 0, 0.40),
    Story("S012", "SKU-100001", "stockout-prone donuts (under-ordered)", 30, 0, 0.45),
    # Transfer pair: same site (ST02, the cheapest transfer) and a Tue/Fri supplier with a 2-day lead, so the
    # receiver's deficit window reaches the transfer's arrival day (a daily supplier refills before any transfer).
    Story("S003", "SKU-100020", "orange juice surplus for a transfer (Plaza Satelite)", 70, 0, 3.20),
    Story("S004", "SKU-100020", "orange juice deficit for a transfer (Plaza Satelite kiosk)", 40, 0, 0.05),
)

# Store-SKU that is written with a key variant in the raw sales layer (alert 9, >= $10,000 of sales).
SKU_KEY_VARIANT = ("S005", "SKU-100007", "SKU100007")
# Unknown codes in the raw sales layer (alert 9, the orphan side). They are excluded by the ETL, so they
# never reach the clean tables or the store KPIs.
ORPHAN_SKUS = ("SKU-700031", "SKU-700052", "SKU-701118")
# Each unknown code stays under 30 distinct sale days: at 30 the ETL infers a product master row for it (PD07) and
# the street sale would stop being an integrity finding.
ORPHAN_ROWS = (
    ("S005", "SKU-700031", 16, 3, 220),
    ("S003", "SKU-700052", 12, 4, 460),
    ("S012", "SKU-701118", 9, 2, 350),
)
# Purchase orders of S011 that never arrive (past their expected date at the window end: alert 6).
LATE_POS = (
    ("S011", "SUP03", "SKU-100023", 16, 24, 520),  # (store, supplier, sku, days late, qty, unit_cost_cents)
    ("S011", "SUP03", "SKU-100007", 11, 18, 540),
    ("S011", "SUP03", "SKU-100021", 11, 12, 460),
)


def stores(n: int = 12) -> tuple[Store, ...]:
    """The first ``n`` stores of the catalogue (tests generate a smaller world)."""
    return STORES[: max(1, min(n, len(STORES)))]


def opened_date(store: Store, window_end: date) -> date | None:
    if store.opened_offset_days is None:
        return None
    return window_end.fromordinal(window_end.toordinal() - store.opened_offset_days)
