"""Filter, urutan, dan chip "Filter aktif" halaman katalog /produk (Figma 1.04, 3.14, 6.02, 6.03).

Semua nilai dari URL divalidasi whitelist / pola sebelum dipakai di query; nilai yang tidak dikenal
diabaikan diam-diam (tidak error, tidak masuk query). Query memakai ORM (terparameter), tanpa SQL mentah.
Aturan gabungan: di dalam satu grup = ATAU (Nike atau Puma), antar grup = DAN (Nike dan EU 42).
"""
import re
from datetime import timedelta

from flask import request, url_for

from extensions import db
from models import Brand, Order, OrderItem, Product, ProductColor, ProductSize, COLORS, PRODUCT_TYPES, now_utc
from models.product import SIZE_PATTERN, convert_size

PER_PAGE = 32
SOLD_STATUSES = ("paid", "shipped", "completed")  # pesanan yang dihitung sebagai terjual
MULTI_LIMIT = 20          # maks. nilai per parameter berulang (cegah URL raksasa)
Q_MAX = 100
PRICE_MAX = 1_000_000_000
NEW_DAYS = 30             # "Produk terbaru" = ditambahkan 30 hari terakhir
BRANDS_VISIBLE = 8        # sisanya di balik "+ n brand lainnya"
SUGGEST_BRANDS = 6        # chip brand di 3.14
SUGGEST_PRODUCTS = 4      # "Mungkin kamu suka" di 3.14

SORTS = {
    "terbaru": "Terbaru",
    "termurah": "Harga termurah",
    "termahal": "Harga termahal",
    "terlaris": "Terlaris",
}
COLLECTIONS = {
    "terbaru": "Produk terbaru",
    "terlaris": "Produk terlaris",
    "terbatas": "Edisi terbatas",
}
STOCKS = {
    "tersedia": "Stok tersedia",
    "habis": "Stok habis",
}
TYPE_LABELS = {
    "sneakers": "Sneakers",
    "running": "Lari",
    "basketball": "Basket",
    "casual": "Kasual",
    "sandals": "Sandal",
}
# Pilihan cepat harga: (label, min, maks); batas tidak tumpang tindih
PRICE_PRESETS = [
    ("< 1 juta", None, 999_999),
    ("1–2 juta", 1_000_000, 1_999_999),
    ("2–3 juta", 2_000_000, 2_999_999),
    ("> 3 juta", 3_000_000, None),
]

_SIZE_RE = re.compile(SIZE_PATTERN)


def _multi(key, allowed=None, pattern=None, max_len=120):
    """Nilai parameter berulang yang lolos whitelist/pola, tanpa duplikat, urutan dipertahankan."""
    values = []
    for raw in request.args.getlist(key):
        value = (raw or "").strip()[:max_len]
        if not value or value in values:
            continue
        if allowed is not None and value not in allowed:
            continue
        if pattern is not None and not pattern.fullmatch(value):
            continue
        values.append(value)
        if len(values) >= MULTI_LIMIT:
            break
    return values


def _price(key):
    """Angka rupiah dari ?harga_min= / ?harga_maks=; titik pemisah ribuan boleh. Selain angka -> None."""
    raw = (request.args.get(key) or "").strip().replace(".", "")[:13]
    if not raw.isdigit():
        return None
    return min(int(raw), PRICE_MAX)


def parse_filters():
    """Baca & validasi semua parameter katalog dari request.args."""
    q = (request.args.get("q") or "").strip()[:Q_MAX]

    brand_slugs = _multi("brand")
    brands = []
    if brand_slugs:
        found = db.session.execute(db.select(Brand).where(Brand.slug.in_(brand_slugs))).scalars().all()
        by_slug = {b.slug: b for b in found}
        brands = [by_slug[s] for s in brand_slugs if s in by_slug]  # slug tak dikenal dibuang

    collections = _multi("koleksi", allowed=COLLECTIONS)
    stocks = _multi("stok", allowed=set(STOCKS) | {"terbatas"})
    # Tautan lama beranda: ?stok=terbatas = koleksi Edisi terbatas
    if "terbatas" in stocks:
        stocks.remove("terbatas")
        if "terbatas" not in collections:
            collections.append("terbatas")

    price_min, price_max = _price("harga_min"), _price("harga_maks")
    if price_min is not None and price_max is not None and price_min > price_max:
        price_min, price_max = price_max, price_min

    # Parameter lama ?urut=terlaris dari beranda tetap jalan (masuk whitelist SORTS)
    sort = request.args.get("urut", "terbaru")
    if sort not in SORTS:
        sort = "terbaru"

    page = request.args.get("page", 1, type=int) or 1

    return {
        "q": q,
        "brands": brands,
        "colors": _multi("warna", allowed=COLORS),
        "sizes": _multi("ukuran", pattern=_SIZE_RE, max_len=4),
        "types": _multi("jenis", allowed=PRODUCT_TYPES),
        "price_min": price_min,
        "price_max": price_max,
        "stocks": stocks,
        "collections": collections,
        "sort": sort,
        "page": max(page, 1),
    }


def sold_subquery(days=NEW_DAYS):
    """Jumlah terjual per produk (pesanan dibayar/dikirim/selesai) dalam `days` hari terakhir."""
    return (
        db.select(ProductSize.product_id, db.func.sum(OrderItem.quantity).label("qty"))
        .join(OrderItem, OrderItem.product_size_id == ProductSize.id)
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.status.in_(SOLD_STATUSES), Order.created_at >= now_utc() - timedelta(days=days))
        .group_by(ProductSize.product_id)
        .subquery()
    )


def apply_filters(query, f):
    """Tambahkan kondisi filter & urutan ke query select(Product)."""
    query = query.where(Product.is_active.is_(True))
    in_stock = Product.sizes.any(ProductSize.stock > 0)

    if f["q"]:
        # Pencarian juga mencocokkan nama brand
        query = query.join(Brand, Brand.id == Product.brand_id).where(
            db.or_(Product.name.icontains(f["q"], autoescape=True), Brand.name.icontains(f["q"], autoescape=True))
        )
    if f["brands"]:
        query = query.where(Product.brand_id.in_([b.id for b in f["brands"]]))
    if f["colors"]:
        query = query.where(Product.colors.any(ProductColor.color.in_(f["colors"])))
    if f["sizes"]:
        # Ukuran dipilih = ukuran itu masih ada stoknya
        query = query.where(Product.sizes.any(db.and_(ProductSize.size.in_(f["sizes"]), ProductSize.stock > 0)))
    if f["types"]:
        query = query.where(Product.product_type.in_(f["types"]))
    if f["price_min"] is not None:
        query = query.where(Product.price >= f["price_min"])
    if f["price_max"] is not None:
        query = query.where(Product.price <= f["price_max"])

    # Dua-duanya dicentang = semua produk
    if f["stocks"] == ["tersedia"]:
        query = query.where(in_stock)
    elif f["stocks"] == ["habis"]:
        query = query.where(~in_stock)

    sold = None
    if f["collections"]:
        options = []
        if "terbaru" in f["collections"]:
            options.append(Product.created_at >= now_utc() - timedelta(days=NEW_DAYS))
        if "terlaris" in f["collections"] or f["sort"] == "terlaris":
            sold = sold_subquery()
        if "terlaris" in f["collections"]:
            options.append(Product.id.in_(db.select(sold.c.product_id)))
        if "terbatas" in f["collections"]:
            options.append(Product.is_limited.is_(True))
        query = query.where(db.or_(*options))

    if f["sort"] == "termurah":
        query = query.order_by(Product.price.asc(), Product.id.desc())
    elif f["sort"] == "termahal":
        query = query.order_by(Product.price.desc(), Product.id.desc())
    elif f["sort"] == "terlaris":
        sold = sold if sold is not None else sold_subquery()
        query = query.outerjoin(sold, sold.c.product_id == Product.id).order_by(
            db.func.coalesce(sold.c.qty, 0).desc(), Product.created_at.desc(), Product.id.desc()
        )
    else:
        query = query.order_by(Product.created_at.desc(), Product.id.desc())
    return query


def _url_without(key, value=None, extra=()):
    """URL katalog sekarang tanpa satu nilai filter (value=None -> buang semua nilai key). Halaman kembali ke 1."""
    args = request.args.to_dict(flat=False)
    args.pop("page", None)
    for k, v in [(key, value), *extra]:
        if v is None:
            args.pop(k, None)
        elif k in args:
            args[k] = [x for x in args[k] if x != v]
    return url_for("shop.catalog", **args)


def price_label(price_min, price_max):
    for label, lo, hi in PRICE_PRESETS:
        if (lo, hi) == (price_min, price_max):
            return "Rp " + label
    rp = lambda n: "Rp " + f"{n:,}".replace(",", ".")
    if price_min is not None and price_max is not None:
        return f"{rp(price_min)} – {rp(price_max)}"
    return f"≥ {rp(price_min)}" if price_min is not None else f"≤ {rp(price_max)}"


def active_chips(f):
    """[(label, href hapus)] untuk baris "Filter aktif"."""
    chips = []
    for b in f["brands"]:
        chips.append((b.name, _url_without("brand", b.slug)))
    for t in f["types"]:
        chips.append((TYPE_LABELS.get(t, t), _url_without("jenis", t)))
    for c in f["colors"]:
        chips.append((COLORS[c][0], _url_without("warna", c)))
    for s in f["sizes"]:
        chips.append((f"EU {s}", _url_without("ukuran", s)))
    if f["price_min"] is not None or f["price_max"] is not None:
        chips.append((price_label(f["price_min"], f["price_max"]), _url_without("harga_min", extra=[("harga_maks", None)])))
    for s in f["stocks"]:
        chips.append((STOCKS[s], _url_without("stok", s)))
    for c in f["collections"]:
        extra = [("stok", "terbatas")] if c == "terbatas" else []
        chips.append((COLLECTIONS[c], _url_without("koleksi", c, extra=extra)))
    return chips


def brand_facets():
    """Semua brand + jumlah produk aktifnya, terbanyak dulu (brand tanpa produk tetap tampil, jumlah 0)."""
    count = db.func.count(Product.id)
    return db.session.execute(
        db.select(Brand, count)
        .outerjoin(Product, db.and_(Product.brand_id == Brand.id, Product.is_active.is_(True)))
        .group_by(Brand.id)
        .order_by(count.desc(), Brand.name)
    ).all()


def size_facets():
    """Ukuran EU yang ada di produk aktif, urut angka, dengan perkiraan US/UK untuk tab tampilan."""
    sizes = db.session.execute(
        db.select(ProductSize.size)
        .join(Product, Product.id == ProductSize.product_id)
        .where(Product.is_active.is_(True))
        .distinct()
    ).scalars().all()
    result = []
    for size in sorted(sizes, key=float):
        conv = convert_size(size) or {}
        result.append({"eu": size, "us": conv.get("us", size), "uk": conv.get("uk", size)})
    return result


def page_window(pagination):
    """Nomor halaman untuk pagination; None = celah (…)."""
    return list(pagination.iter_pages(left_edge=1, left_current=1, right_current=2, right_edge=1))
