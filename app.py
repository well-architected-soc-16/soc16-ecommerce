from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from audit import init_audit, WIB
from config import Config
from extensions import db, migrate, csrf

# CSP ketat: semua aset dari /static sendiri (tanpa CDN, tanpa script/style inline, tanpa iframe pihak ketiga).
# Jangan longgarkan dengan 'unsafe-inline' / domain luar; pindahkan kodenya ke static/ (lihat CLAUDE.md bagian CSS).
CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=()",
}


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:  # hanya untuk pytest (mis. database SQLite di memori)
        app.config.update(test_config)

    if app.config["TRUST_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    init_audit(app)

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    # Header keamanan untuk SEMUA respons (halaman, /static, error). HSTS sengaja tidak di sini: diatur Nginx.
    # setdefault: route tertentu masih bisa menimpa kalau benar-benar perlu (mis. CSP khusus).
    @app.after_request
    def set_security_headers(response):
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    import models  # noqa: F401  (daftarkan semua tabel untuk Flask-Migrate)

    from routes.auth import auth_bp
    from routes.admin import admin_bp
    import routes.admin_payments  # noqa: F401  (route verifikasi pembayaran di admin_bp)
    from routes.shop import shop_bp
    from routes.wishlist import wishlist_bp, wishlist_ids
    from routes.addresses import address_bp
    from routes.cart import cart_bp, cart_count
    from routes.checkout import order_bp
    import routes.orders  # noqa: F401  (Pesanan saya & detail di order_bp)
    import routes.admin_orders  # noqa: F401  (kelola pesanan di admin_bp)
    import routes.admin_users  # noqa: F401  (kelola user di admin_bp)
    import routes.admin_reports  # noqa: F401  (laporan transaksi di admin_bp)
    import routes.reviews  # noqa: F401  (ulasan & foto ulasan di shop_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(shop_bp)
    app.register_blueprint(wishlist_bp)
    app.register_blueprint(address_bp)
    app.register_blueprint(cart_bp)
    app.register_blueprint(order_bp)

    from errors import register_error_pages
    register_error_pages(app)  # 400/403/404/405/500 (#72)

    # File terlalu besar (MAX_CONTENT_LENGTH): kembali ke halaman upload dengan pesan, bukan halaman 413 polos
    from flask import flash, redirect, request
    from werkzeug.exceptions import RequestEntityTooLarge

    @app.errorhandler(RequestEntityTooLarge)
    def too_large(error):
        if request.endpoint == "order.pay":
            flash("Ukuran file maksimal 2 MB.", "error")
            return redirect(request.path)
        if request.endpoint in ("admin.product_create", "admin.product_edit"):
            flash("Ukuran foto produk terlalu besar. Maksimal 2 MB.", "error")
            return redirect(request.path)
        if request.endpoint in ("shop.review_create", "shop.review_edit"):
            flash("Total ukuran foto terlalu besar. Maksimal 3 foto, masing-masing 2 MB.", "error")
            from flask import url_for
            args = request.view_args or {}
            if request.endpoint == "shop.review_edit":
                return redirect(url_for("shop.review_edit", review_id=args.get("review_id")))
            return redirect(url_for("shop.detail", slug=args.get("slug")) + "#ulasan")
        return error

    # Global (bukan context processor) supaya terbaca juga di macro yang di-import, mis. product_card
    from utils import current_path, url_with
    app.jinja_env.globals.update(
        wishlist_ids=wishlist_ids, cart_count=cart_count, current_path=current_path, url_with=url_with,
    )

    from commands import (
        activate_admin, change_admin_password, create_admin, deactivate_admin, purge_audit_log, seed,
        seed_reviews_command,
    )
    app.cli.add_command(create_admin)
    app.cli.add_command(deactivate_admin)
    app.cli.add_command(activate_admin)
    app.cli.add_command(change_admin_password)
    app.cli.add_command(seed)
    app.cli.add_command(purge_audit_log)
    app.cli.add_command(seed_reviews_command)

    @app.template_filter("rupiah")
    def format_rupiah(value):
        return "Rp " + f"{value:,.0f}".replace(",", ".")

    from models import color_label, color_hex, convert_size
    app.add_template_filter(color_label, "color_label")   # convert eng ke ind
    app.add_template_filter(color_hex, "color_hex")       # convert eng ke #??????
    app.add_template_filter(convert_size, "size_us_uk")   # convert size ke uk,us
    from models import SHIPPING_METHODS
    app.add_template_global(SHIPPING_METHODS, "SHIPPING_METHODS")  # label/ongkir kurir (#62)

    @app.template_filter("wib")
    def format_wib(dt):
        return dt.astimezone(WIB).strftime("%d-%m-%Y %H:%M:%S") if dt else "-"

    @app.template_filter("sejak")
    def time_ago(dt):
        """'16 menit lalu', '10 jam lalu', '3 hari lalu'."""
        if not dt:
            return "-"
        from datetime import timezone
        from models import now_utc
        if dt.tzinfo is None:  # SQLite (uji) mengembalikan waktu tanpa zona; nilainya UTC
            dt = dt.replace(tzinfo=timezone.utc)
        minutes = max(int((now_utc() - dt).total_seconds() // 60), 0)
        if minutes < 1:
            return "baru saja"
        if minutes < 60:
            return f"{minutes} menit lalu"
        if minutes < 60 * 24:
            return f"{minutes // 60} jam lalu"
        return f"{minutes // (60 * 24)} hari lalu"

    MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

    @app.template_filter("tanggal")
    def format_tanggal(dt):
        """12 Nov 2026 (WIB)."""
        if not dt:
            return "-"
        dt = dt.astimezone(WIB)
        return f"{dt.day} {MONTHS[dt.month - 1]} {dt.year}"

    @app.template_filter("desimal")
    def format_desimal(value, places=1):
        """4.6 -> "4,6" (koma desimal Indonesia)."""
        return f"{value:.{places}f}".replace(".", ",")

    @app.template_filter("nama_singkat")
    def short_name(name):
        """Privasi ulasan: "Rina Putri Sari" -> "Rina S."; satu kata tetap utuh."""
        words = (name or "").split()
        if not words:
            return "Pembeli"
        return words[0] if len(words) == 1 else f"{words[0]} {words[-1][0].upper()}."

    @app.template_filter("inisial")
    def initials(name):
        words = (name or "").split()
        return "".join(w[0] for w in (words[:1] + words[1:][-1:])).upper() or "?"

    return app
