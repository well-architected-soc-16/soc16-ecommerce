import secrets
from datetime import timedelta

import click
from flask.cli import with_appcontext

from audit import catat
from extensions import db
from models import (
    AuditLog, User, Brand, ProductGroup, Product, ProductColor, ProductSize,
    Order, OrderItem, Review, color_label, now_utc,
)
from utils import buat_slug


LOG_RETENTION_DAYS = 90  # tercantum di halaman /kebijakan (#80)
PURGE_BATCH = 5000


@click.command("hapus-log-lama")
@click.option("--hari", default=LOG_RETENTION_DAYS, show_default=True, type=click.IntRange(min=30),
              help="Hapus log audit yang lebih tua dari sekian hari (minimal 30).")
@click.option("--coba", is_flag=True, help="Hanya hitung, tidak menghapus.")
@with_appcontext
def purge_audit_log(hari, coba):
    """Retensi log audit (#80). Jalankan harian lewat cron/systemd timer di srv-web.
    Dihapus bertahap per 5000 baris supaya tabel tidak terkunci lama."""
    cutoff = now_utc() - timedelta(days=hari)
    old = db.select(AuditLog.id).where(AuditLog.created_at < cutoff)
    total = db.session.scalar(db.select(db.func.count()).select_from(old.subquery())) or 0
    if coba:
        click.echo(f"{total} baris log audit lebih tua dari {hari} hari (tidak dihapus, mode --coba).")
        return
    deleted = 0
    while True:
        ids = db.session.execute(old.order_by(AuditLog.id).limit(PURGE_BATCH)).scalars().all()
        if not ids:
            break
        db.session.execute(db.delete(AuditLog).where(AuditLog.id.in_(ids)))
        db.session.commit()
        deleted += len(ids)
    # Dicatat SETELAH penghapusan supaya catatan ini sendiri tidak ikut terhapus
    catat("audit_log_purged", email="cli", rows=deleted, older_than_days=hari,
          cutoff=cutoff.isoformat(timespec="seconds"), via="cli")
    click.echo(f"{deleted} baris log audit lebih tua dari {hari} hari dihapus.")


@click.command("buat-admin")
@click.option("--email", prompt=True)
@click.option("--name", prompt="Nama")
@click.password_option()
@with_appcontext
def create_admin(email, name, password):
    email = email.strip().lower()

    exists = db.session.execute(db.select(User.id).filter_by(email=email)).first()
    if exists:
        raise click.ClickException("Email sudah terdaftar.")

    if len(password) < 12:
        raise click.ClickException("Password admin minimal 12 karakter.")

    admin = User(email=email, name=name.strip(), role="admin")
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    click.echo(f"Admin {email} berhasil dibuat.")


@click.command("ganti-password-admin")
@click.argument("email")
@click.password_option(prompt="Password baru")
@with_appcontext
def change_admin_password(email, password):
    """Ganti password admin dari server (#74). Web tidak bisa mengganti password/email admin.
    Sesi admin itu di semua perangkat otomatis keluar (token sesi turunan hash password)."""
    email = email.strip().lower()
    user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none()
    if user is None or not user.is_admin:
        raise click.ClickException("Akun admin dengan email itu tidak ditemukan.")
    if len(password) < 12 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise click.ClickException("Password admin minimal 12 karakter, berisi huruf dan angka.")
    if user.check_password(password):
        raise click.ClickException("Password baru harus berbeda dari password lama.")
    user.set_password(password)
    user.failed_login_count = 0
    user.locked_until = None
    db.session.commit()
    catat("password_changed", email="cli", target_user_id=user.id, target_role="admin", via="cli")
    click.echo(f"Password admin {email} diganti. Semua sesinya otomatis keluar.")


def _set_admin_active(email, active):
    """Akun admin hanya bisa dinonaktifkan/diaktifkan dari server (#68), bukan dari halaman web."""
    email = email.strip().lower()
    user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none()
    if user is None or not user.is_admin:
        raise click.ClickException("Akun admin dengan email itu tidak ditemukan.")
    if active is False:
        others = db.session.scalar(
            db.select(db.func.count(User.id)).where(User.role == "admin", User.is_active.is_(True), User.id != user.id)
        ) or 0
        if others == 0:
            raise click.ClickException("Ini satu-satunya admin aktif. Buat/aktifkan admin lain dulu.")
    user.is_active = active
    db.session.commit()
    catat("user_activated" if active else "user_deactivated", email="cli", target_user_id=user.id, target_role="admin",
          via="cli")
    click.echo(f"Admin {email} {'diaktifkan' if active else 'dinonaktifkan'}.")


@click.command("nonaktifkan-admin")
@click.argument("email")
@with_appcontext
def deactivate_admin(email):
    _set_admin_active(email, False)


@click.command("aktifkan-admin")
@click.argument("email")
@with_appcontext
def activate_admin(email):
    _set_admin_active(email, True)


# Data contoh untuk development: brand, model (grup varian), produk + warna + stok per ukuran
SEED_BRANDS = ["Adidas", "Nike", "New Balance", "Puma", "Converse"]


def _p(brand, group, name, colors, audience, ptype, price, sizes, featured=False, **spec):
    """Satu produk contoh. colors = kunci COLORS (1–3), sizes = {ukuran EU: stok}, spec = material/fit/sku/is_limited."""
    return dict(brand=brand, group=group, name=name, colors=colors, audience=audience, ptype=ptype,
                price=price, sizes=sizes, featured=featured, spec=spec)


SEED_PRODUCTS = [
    _p("Adidas", "Samba OG", "Adidas Samba OG Putih", ["white", "black"], "unisex", "sneakers", 1_700_000,
       {"39": 3, "40": 5, "41": 4, "42": 2}, True, material="Kulit", fit="Regular", sku="ADS-SAMBA-WHT"),
    _p("Adidas", "Samba OG", "Adidas Samba OG Hitam", ["black", "white"], "unisex", "sneakers", 1_700_000,
       {"40": 2, "41": 1, "42": 0}, material="Kulit", fit="Regular", sku="ADS-SAMBA-BLK"),
    _p("Adidas", None, "Adidas Ultraboost Light", ["black"], "men", "running", 2_900_000,
       {"41": 4, "42": 3, "42.5": 2, "43": 2}, material="Primeknit", fit="Regular", sku="ADS-UBL-BLK"),
    _p("Nike", "Air Force 1", "Nike Air Force 1 Putih", ["white"], "unisex", "sneakers", 1_550_000,
       {"38": 6, "39": 6, "40": 5, "41": 4}, True, material="Kulit", fit="Regular", sku="NKE-AF1-WHT"),
    _p("Nike", "Air Force 1", "Nike Air Force 1 Hitam", ["black"], "unisex", "sneakers", 1_550_000,
       {"40": 2, "41": 1}, sku="NKE-AF1-BLK"),
    _p("Nike", None, "Nike Pegasus 41", ["blue", "orange"], "men", "running", 2_100_000,
       {"41": 3, "42": 3, "43": 1}, material="Mesh", fit="Regular", sku="NKE-PEG41-BLU"),
    _p("Nike", None, "Nike Giannis Immortality 4", ["red"], "men", "basketball", 1_400_000,
       {"42": 2, "43": 2, "44": 1}, sku="NKE-GIA4-RED"),
    _p("New Balance", "530", "New Balance 530 Silver", ["silver", "white", "navy"], "unisex", "sneakers", 1_600_000,
       {"38": 3, "39": 4, "40": 4}, True, material="Mesh & sintetis", fit="Regular", sku="NB-530-SLV"),
    _p("New Balance", "530", "New Balance 530 Putih", ["white"], "women", "sneakers", 1_600_000,
       {"37": 2, "38": 2}, sku="NB-530-WHT"),
    _p("Puma", None, "Puma Palermo", ["green", "cream"], "unisex", "casual", 1_300_000,
       {"39": 1, "40": 1}, material="Suede", fit="Sempit", sku="PMA-PAL-GRN", is_limited=True),
    _p("Converse", None, "Converse Chuck 70 Hi", ["black"], "unisex", "casual", 1_100_000,
       {"38": 5, "39": 5, "40": 5, "41": 5}, material="Kanvas", fit="Regular", sku="CNV-C70-BLK"),
    _p("Converse", None, "Converse Chuck Taylor Kids", ["red"], "kids", "casual", 650_000,
       {"28": 2, "28.5": 2, "29": 3, "29.5": 1}, material="Kanvas", fit="Regular", sku="CNV-CTK-RED"),
]


@click.command("seed")
@with_appcontext
def seed():
    """Isi data contoh. Hanya jalan kalau tabel produk masih kosong."""
    if db.session.scalar(db.select(db.func.count(Product.id))):
        raise click.ClickException("Tabel produk sudah berisi data. Seed dibatalkan.")

    brands = {name: Brand(name=name, slug=buat_slug(name)) for name in SEED_BRANDS}
    groups = {}  # kunci (brand, model): grup varian berlaku per brand
    for item in SEED_PRODUCTS:
        key = (item["brand"], item["group"])
        if item["group"] and key not in groups:
            groups[key] = ProductGroup(brand=brands[item["brand"]], name=item["group"])
        product = Product(
            brand=brands[item["brand"]],
            group=groups.get(key),
            name=item["name"],
            slug=buat_slug(item["name"]),
            description=f"{item['name']}. Data contoh untuk pengembangan.",
            audience=item["audience"],
            product_type=item["ptype"],
            price=item["price"],
            is_featured=item["featured"],
            colors=[ProductColor(color=c) for c in item["colors"]],
            sizes=[ProductSize(size=s, stock=n) for s, n in item["sizes"].items()],
            **item["spec"],
        )
        db.session.add(product)

    db.session.commit()
    click.echo(f"Seed selesai: {len(brands)} brand, {len(SEED_PRODUCTS)} produk.")

    by_sku = {p.sku: p for p in db.session.execute(db.select(Product)).scalars()}
    targets = [by_sku[sku] for sku in SEED_REVIEW_SKUS]
    click.echo(seed_reviews(targets))


# ---------- Ulasan contoh (#34) ----------

# Pembeli contoh: password acak (tidak bisa dipakai login), email domain .test
SEED_CUSTOMERS = ["Rina Putri", "Budi Santoso", "Sari Dewi Lestari", "Andi Wijaya", "Maya", "Dimas Pratama"]
SEED_EMAIL = "seed-{}@contoh.test"

# Per produk target: (indeks pembeli, rating, komentar, simpan ukuran?, berapa hari lalu)
SEED_REVIEWS = [
    [
        (0, 5, "Nyaman dipakai seharian, ukurannya pas. Pengiriman cepat.", True, 2),
        (1, 4, "Bagus, tapi solnya agak keras di minggu pertama.", True, 5),
        (2, 5, "Warnanya sama persis dengan foto. Suka!", True, 9),
        (3, 3, "Kualitas oke, tapi ukurannya sedikit kecil. Saran naik setengah ukuran.", True, 14),
        (4, 5, "Sudah kedua kalinya beli di sini, aman.", False, 20),
        (5, 2, None, False, 26),
    ],
    [
        (0, 4, "Ringan untuk lari pagi, bantalannya empuk.", True, 3),
        (2, 5, "Mantap untuk latihan 10K.", True, 11),
        (3, 4, "Sesuai harga. Jahitan rapi.", False, 18),
    ],
    [
        (1, 5, "Desainnya klasik, gampang dipadukan.", True, 7),
    ],
]
SEED_REVIEW_SKUS = ["ADS-SAMBA-WHT", "NKE-PEG41-BLU", "NB-530-SLV"]  # dipakai `flask seed`


def _order_number():
    while True:
        number = "PRN-" + secrets.token_hex(3).upper()
        if not db.session.execute(db.select(Order.id).filter_by(order_number=number)).first():
            return number


def seed_reviews(products):
    """Buat pembeli contoh + pesanan completed + ulasan untuk produk target (urut = SEED_REVIEWS).

    Stok tidak dikurangi (hanya riwayat contoh). Mengembalikan teks ringkasan.
    """
    customers = []
    for name in SEED_CUSTOMERS:
        user = User(email=SEED_EMAIL.format(buat_slug(name)), name=name, role="customer")
        user.set_password(secrets.token_urlsafe(32))
        db.session.add(user)
        customers.append(user)

    now = now_utc()
    count = 0
    for product, entries in zip(products, SEED_REVIEWS):
        sizes = list(product.sizes)
        if not sizes:
            continue
        for i, (who, rating, comment, keep_size, days) in enumerate(entries):
            size = sizes[i % len(sizes)]
            created = now - timedelta(days=days)
            ordered = created - timedelta(days=5)
            price = product.price
            order = Order(
                user=customers[who], order_number=_order_number(), status="completed",
                subtotal=price, shipping_cost=0, total_amount=price,
                recipient_name=customers[who].name, recipient_phone="080000000000",
                shipping_address="Alamat contoh (data seed)",
                created_at=ordered, paid_at=ordered + timedelta(hours=2),
                shipped_at=ordered + timedelta(days=1), completed_at=ordered + timedelta(days=3),
                items=[OrderItem(
                    product_size=size, product_name=product.name, size=size.size,
                    color=" / ".join(color_label(k) for k in product.color_keys) or None,
                    unit_price=price, quantity=1, subtotal=price,
                )],
            )
            db.session.add(order)
            db.session.add(Review(
                product=product, user=customers[who], order=order,
                size=size.size if keep_size else None,
                rating=rating, comment=comment, created_at=created, updated_at=created,
            ))
            count += 1

    db.session.commit()
    names = ", ".join(p.name for p in products[: len(SEED_REVIEWS)])
    return f"Ulasan contoh: {count} ulasan dari {len(customers)} pembeli untuk: {names}."


@click.command("seed-ulasan")
@with_appcontext
def seed_reviews_command():
    """Tambah ulasan contoh ke database dev yang sudah berisi produk. Hanya sekali."""
    if db.session.execute(
        db.select(User.id).where(User.email.like(SEED_EMAIL.format("%")))
    ).first():
        raise click.ClickException("Ulasan contoh sudah pernah dibuat (pembeli seed-*@contoh.test ada). Dibatalkan.")

    # Pakai SKU seed kalau ada; kalau tidak (data dev lama), ambil produk aktif pertama yang punya ukuran,
    # utamakan yang punya varian warna supaya bagian varian ikut teruji.
    by_sku = {
        p.sku: p for p in db.session.execute(
            db.select(Product).where(Product.sku.in_(SEED_REVIEW_SKUS), Product.is_active.is_(True))
        ).scalars()
    }
    targets = [by_sku[sku] for sku in SEED_REVIEW_SKUS if sku in by_sku]
    if len(targets) < len(SEED_REVIEWS):
        candidates = db.session.execute(
            db.select(Product)
            .where(Product.is_active.is_(True), Product.sizes.any())
            .order_by(Product.group_id.is_(None), Product.id)
        ).scalars().all()
        for p in candidates:
            if len(targets) >= len(SEED_REVIEWS):
                break
            if p not in targets:
                targets.append(p)
    if not targets:
        raise click.ClickException("Belum ada produk aktif dengan ukuran. Jalankan `flask seed` atau tambah produk dulu.")

    click.echo(seed_reviews(targets))
