import os

from flask import Blueprint, abort, render_template, request, redirect, send_file, url_for, current_app, g
from sqlalchemy.orm import selectinload

from extensions import db
from models import (
    Brand, Product, ProductSize, Order, OrderItem, Review, COLORS,
)
from product_images import MIME as PRODUCT_IMAGE_MIME, image_path as product_image_path
from routes import katalog

shop_bp = Blueprint("shop", __name__)

# Hero beranda. "link" = (endpoint, parameter url_for, anchor); gambar opsional di static/img/banner/.
# Teks hanya menjanjikan hal yang memang sudah ada atau sedang dibangun di fitur.md.
SLIDES = [
    {
        "image": "adidas-1.jpg",
        "label": "Baru",
        "title": "Koleksi terbaru",
        "text": "Sneakers, lari, dan kasual dari brand pilihan.",
        "button": "Belanja sekarang",
        "link": ("shop.catalog", {}, ""),
    },
    {
        "image": "nb.jpg",
        "label": "Belanja aman",
        "title": "Pembayaran dicek admin",
        "text": "Pesanan diproses setelah bukti bayar diverifikasi.",
        "button": "Lihat produk",
        "link": ("shop.catalog", {}, ""),
    },
    {
        "image": "nike-2.jpg",
        "label": "Pilihan",
        "title": "Pilihan minggu ini",
        "text": "Dikurasi admin Pururuna.",
        "button": "Lihat pilihan",
        "link": ("shop.index", {}, "#pilihan"),
    },
    {
        "image": "banner-4.jpg",
        "label": "Akun aman",
        "title": "Akun terlindungi",
        "text": "Terkunci otomatis setelah beberapa kali salah password.",
        "button": "Daftar sekarang",
        "link": ("auth.register", {}, ""),
    },
    {
        "image": "banner-5.jpg",
        "label": "Semua brand",
        "title": "Temukan pasanganmu",
        "text": "Cari sepatu dari brand favoritmu.",
        "button": "Lihat katalog",
        "link": ("shop.catalog", {}, ""),
    },
]

# Kotak "Jelajahi koleksi". Parameternya diproses filter katalog (routes/katalog.py).
COLLECTIONS = [
    {"title": "Top 50 sepatu", "text": "Paling dicari minggu ini", "params": {"urut": "terlaris"}, "image": "top-50.jpg"},
    {"title": "Sepatu lari", "text": "Ringan untuk latihan harian", "params": {"jenis": "running"}, "image": "lari.jpg"},
    {"title": "Di bawah Rp 1 juta", "text": "Hemat tanpa kompromi", "params": {"harga_maks": 1000000}, "image": "hemat.jpg"},
    {"title": "Edisi terbatas", "text": "Stok sedikit, cepat habis", "params": {"stok": "terbatas"}, "image": "terbatas.jpg"},
]

SHELF_LIMIT = 10          # maks. kartu per rak geser
TOP_BRANDS_LIMIT = 7      # kotak "Belanja per brand"
BESTSELLER_DAYS = 30
SOLD_STATUSES = katalog.SOLD_STATUSES

RELATED_LIMIT = 10
REVIEWS_FIRST = 3        # ulasan yang tampil pertama
REVIEWS_MORE = 20        # tambahan per klik "Lihat N ulasan lainnya"
REVIEW_PAGE_MAX = 50     # batas ?ulasan_hal (cegah limit raksasa)
# ?ulasan= -> (label chip, kondisi)
REVIEW_FILTERS = {
    "semua": ("Semua", None),
    "5": ("5★", lambda: Review.rating == 5),
    "4": ("4★", lambda: Review.rating == 4),
    "3": ("3★ ke bawah", lambda: Review.rating <= 3),
    "foto": ("Dengan foto", lambda: Review.photos.any()),
}
# ?ulasan_urut= -> (label, urutan)
REVIEW_SORTS = {
    "terbaru": ("Terbaru", lambda: (Review.created_at.desc(), Review.id.desc())),
    "tertinggi": ("Rating tertinggi", lambda: (Review.rating.desc(), Review.created_at.desc())),
    "terendah": ("Rating terendah", lambda: (Review.rating.asc(), Review.created_at.desc())),
}


def _with_card_data(query):
    # Kartu produk butuh brand + ukuran (total_stock): muat sekaligus, tanpa N+1
    return query.options(selectinload(Product.sizes), selectinload(Product.brand))


def _static_exists(*parts):
    return os.path.isfile(os.path.join(current_app.static_folder, *parts))


def catalog_data():
    f = katalog.parse_filters()
    query = _with_card_data(katalog.apply_filters(db.select(Product), f))
    pagination = db.paginate(query, page=f["page"], per_page=katalog.PER_PAGE, error_out=False)
    if pagination.pages and f["page"] > pagination.pages:  # ?page=999 -> halaman terakhir
        pagination = db.paginate(query, page=pagination.pages, per_page=katalog.PER_PAGE, error_out=False)

    chips = katalog.active_chips(f)
    brand_rows = katalog.brand_facets()
    selected = {b.id for b in f["brands"]}
    data = {
        "f": f,
        "pagination": pagination,
        "pages": katalog.page_window(pagination),
        "chips": chips,
        # "Hapus semua": buang semua filter, kata kunci & urutan tetap
        "clear_url": url_for("shop.catalog", q=f["q"] or None, urut=f["sort"] if f["sort"] != "terbaru" else None),
        "brand_rows": brand_rows,
        "brands_visible": katalog.BRANDS_VISIBLE,
        # Brand terpilih yang ada di daftar tersembunyi -> daftar dibuka
        "brands_more_open": any(b.id in selected for b, _n in brand_rows[katalog.BRANDS_VISIBLE:]),
        "size_rows": katalog.size_facets(),
        "colors": COLORS,
        "sorts": katalog.SORTS,
        "stocks": katalog.STOCKS,
        "collections": katalog.COLLECTIONS,
        "price_presets": katalog.PRICE_PRESETS,
        "per_page": katalog.PER_PAGE,
    }

    # 3.14 hasil kosong: saran brand (yang punya produk) + "Mungkin kamu suka"
    if pagination.total == 0:
        data["suggest_brands"] = [b for b, n in brand_rows if n > 0][: katalog.SUGGEST_BRANDS]
        data["suggest_products"] = db.session.execute(
            _with_card_data(
                db.select(Product).where(Product.is_active.is_(True), Product.sizes.any(ProductSize.stock > 0))
            )
            .order_by(Product.created_at.desc(), Product.id.desc())
            .limit(katalog.SUGGEST_PRODUCTS)
        ).scalars().all()
    return data


def home_data():
    slides = [
        {
            **slide,
            "href": url_for(slide["link"][0], **slide["link"][1]) + slide["link"][2],
            "has_image": _static_exists("img", "banner", slide["image"]),
        }
        for slide in SLIDES
    ]

    collections = [
        {
            **c,
            "href": url_for("shop.catalog", **c["params"]),
            "has_image": _static_exists("img", "koleksi", c["image"]),
        }
        for c in COLLECTIONS
    ]

    active = Product.is_active.is_(True)

    top_brands = db.session.execute(
        db.select(Brand)
        .join(Product, Product.brand_id == Brand.id)
        .where(active)
        .group_by(Brand.id)
        .order_by(db.func.count(Product.id).desc(), Brand.name)
        .limit(TOP_BRANDS_LIMIT)
    ).scalars().all()

    newest = db.session.execute(
        _with_card_data(db.select(Product).where(active))
        .order_by(Product.created_at.desc(), Product.id.desc())
        .limit(SHELF_LIMIT)
    ).scalars().all()

    sold = katalog.sold_subquery(BESTSELLER_DAYS)
    bestsellers = db.session.execute(
        _with_card_data(db.select(Product).join(sold, sold.c.product_id == Product.id).where(active))
        .order_by(sold.c.qty.desc(), Product.id.desc())
        .limit(SHELF_LIMIT)
    ).scalars().all()

    featured = db.session.execute(
        _with_card_data(db.select(Product).where(active, Product.is_featured.is_(True)))
        .order_by(Product.created_at.desc(), Product.id.desc())
        .limit(SHELF_LIMIT)
    ).scalars().all()

    return {
        "slides": slides,
        "collections": collections,
        "top_brands": top_brands,
        "newest": newest,
        "bestsellers": bestsellers,
        "featured": featured,
    }


@shop_bp.app_context_processor
def inject_brand_menu():
    """Daftar brand untuk dropdown Brand di header toko.

    Berupa fungsi supaya query hanya jalan di halaman yang benar-benar memanggilnya
    (header toko), bukan di setiap render template (mis. halaman admin).
    """
    def brand_menu():
        return db.session.execute(db.select(Brand).order_by(Brand.name)).scalars().all()
    return {"brand_menu": brand_menu}


# Halaman kebijakan (#80, Figma 3.10). Isi harus sesuai yang benar-benar dilakukan aplikasi;
# ubah tanggal ini setiap isi kebijakan berubah.
POLICY_UPDATED = "18 Desember 2026"


@shop_bp.route("/kebijakan")
def policy():
    from commands import LOG_RETENTION_DAYS
    from routes.auth import LOCK_DURATION, MAX_FAILED
    return render_template(
        "shop/policy.html", updated=POLICY_UPDATED, retention_days=LOG_RETENTION_DAYS,
        max_failed=MAX_FAILED, lock_minutes=int(LOCK_DURATION.total_seconds() // 60),
        idle_minutes=int(current_app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() // 60),
    )


@shop_bp.route("/")
def index():
    # Tautan lama (sebelum katalog pindah ke /produk) tetap jalan
    if any(request.args.get(k) for k in ("q", "brand", "page")):
        return redirect(url_for("shop.catalog", **request.args.to_dict()))
    return render_template("index.html", **home_data())


@shop_bp.route("/produk")
def catalog():
    return render_template("shop/catalog.html", **catalog_data())


def _review_summary(product_id):
    """Rata-rata, jumlah, dan distribusi rating 5..1 dalam satu query."""
    rows = db.session.execute(
        db.select(Review.rating, db.func.count(Review.id))
        .where(Review.product_id == product_id)
        .group_by(Review.rating)
    ).all()
    dist = {star: 0 for star in range(5, 0, -1)}
    for rating, count in rows:
        dist[rating] = count
    total = sum(dist.values())
    average = sum(star * n for star, n in dist.items()) / total if total else 0
    return {"total": total, "average": average, "dist": dist}


def _review_status(product):
    """Isi kartu TULIS ULASAN (#70): (status, ulasan milik user atau None, (order_id, ukuran) pembelian atau None)."""
    if g.user is None:
        return "guest", None, None
    if g.user.is_admin:
        return "admin", None, None
    mine = db.session.execute(
        db.select(Review).filter_by(user_id=g.user.id, product_id=product.id)
    ).scalar_one_or_none()
    if mine:
        return "reviewed", mine, None
    from routes.reviews import purchase_of
    bought = purchase_of(g.user.id, product.id)
    return ("eligible" if bought else "not_buyer"), None, bought


def _reviews(product_id):
    review_filter = request.args.get("ulasan", "semua")
    if review_filter not in REVIEW_FILTERS:
        review_filter = "semua"
    review_sort = request.args.get("ulasan_urut", "terbaru")
    if review_sort not in REVIEW_SORTS:
        review_sort = "terbaru"
    page = min(max(request.args.get("ulasan_hal", 1, type=int) or 1, 1), REVIEW_PAGE_MAX)
    limit = REVIEWS_FIRST + (page - 1) * REVIEWS_MORE

    query = db.select(Review).where(Review.product_id == product_id)
    condition = REVIEW_FILTERS[review_filter][1]
    if condition:
        query = query.where(condition())

    matched = db.session.scalar(query.with_only_columns(db.func.count(Review.id)).order_by(None)) or 0
    reviews = db.session.execute(
        query.options(selectinload(Review.user), selectinload(Review.photos))
        .order_by(*REVIEW_SORTS[review_sort][1]())
        .limit(limit)
    ).scalars().all()

    return {
        "reviews": reviews,
        "review_matched": matched,
        "review_more": min(REVIEWS_MORE, matched - len(reviews)),
        "review_next_page": page + 1,
        "review_filter": review_filter,
        "review_sort": review_sort,
        "review_filters": {key: label for key, (label, _c) in REVIEW_FILTERS.items()},
        "review_sorts": {key: label for key, (label, _o) in REVIEW_SORTS.items()},
    }


@shop_bp.route("/produk/foto/<filename>")
def product_image(filename):
    """Foto produk di luar web root; hanya file tercatat di DB & produk aktif (atau admin)."""
    path = product_image_path(filename)
    if path is None:
        abort(404)
    is_admin = bool(g.user and g.user.is_admin)
    query = db.select(Product.id).where(Product.image_filename == filename)
    if not is_admin:
        query = query.where(Product.is_active.is_(True))
    if db.session.execute(query).first() is None or not os.path.isfile(path):
        abort(404)
    response = send_file(path, mimetype=PRODUCT_IMAGE_MIME[os.path.splitext(filename)[1]], max_age=0 if is_admin else 3600)
    if is_admin:
        response.headers["Cache-Control"] = "private, no-store"
    return response


@shop_bp.route("/produk/<slug>")
def detail(slug):
    # Produk tersembunyi -> 404 untuk semua (termasuk admin; admin melihat lewat /admin/produk)
    product = db.first_or_404(
        _with_card_data(db.select(Product).filter_by(slug=slug, is_active=True))
        .options(selectinload(Product.colors), selectinload(Product.group))
    )

    # Semua varian aktif di grup model yang sama, termasuk produk ini (untuk thumbnail warna)
    variants = [product]
    if product.group_id:
        variants = db.session.execute(
            _with_card_data(
                db.select(Product).where(
                    Product.group_id == product.group_id, Product.is_active.is_(True)
                )
            )
            .options(selectinload(Product.colors))
            .order_by(Product.id)
        ).scalars().all()
    other_variants = [v for v in variants if v.id != product.id]

    # Produk terkait: brand atau jenis sama; brand sama didahulukan. Varian grup ini sudah punya rak sendiri.
    related_query = db.select(Product).where(
        Product.is_active.is_(True),
        Product.id != product.id,
        db.or_(Product.brand_id == product.brand_id, Product.product_type == product.product_type),
    )
    if product.group_id:
        related_query = related_query.where(
            db.or_(Product.group_id.is_(None), Product.group_id != product.group_id)
        )
    related = db.session.execute(
        _with_card_data(related_query)
        .order_by(
            db.case((Product.brand_id == product.brand_id, 0), else_=1),
            Product.created_at.desc(),
            Product.id.desc(),
        )
        .limit(RELATED_LIMIT)
    ).scalars().all()

    in_stock = sorted((s.size for s in product.sizes if s.stock > 0), key=float)

    review_status, my_review, purchase = _review_status(product)
    from forms.review import ReviewForm
    return render_template(
        "shop/detail.html",
        review_form=ReviewForm(formdata=None),
        my_review=my_review,
        purchase=purchase,
        product=product,
        variants=variants,
        other_variants=other_variants,
        related=related,
        in_stock_sizes=in_stock,
        summary=_review_summary(product.id),
        review_status=review_status,
        **_reviews(product.id),
    )
