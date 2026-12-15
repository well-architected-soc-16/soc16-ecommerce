"""Checkout 3.04, upload bukti bayar 3.05, batal pesanan (issue #37).

Aturan:
- Hanya customer (tamu -> Masuk; admin -> sama seperti keranjang). Pesanan dicari dengan order_number
  DAN user_id pemilik -> pesanan orang lain = 404 (tidak ada IDOR).
- Harga, jumlah, dan total tidak pernah diambil dari form: dihitung ulang dari keranjang + products.price
  di dalam transaksi. Baris product_sizes dikunci (SELECT ... FOR UPDATE, urut id supaya tidak deadlock),
  jadi dua checkout bersamaan untuk ukuran yang sama antre: yang kedua melihat stok yang sudah berkurang.
  CHECK stock >= 0 di database jadi pengaman terakhir.
- Upload bukti hanya saat status pending_payment (pertama kali atau setelah ditolak). Isi file dicek di payments.py.
- Batal hanya saat pending_payment (belum ada bukti yang menunggu diperiksa); stok dikembalikan.
"""
import logging
import secrets
from datetime import timedelta, timezone

from flask import Blueprint, abort, current_app, flash, g, jsonify, make_response, redirect, render_template, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from audit import catat
from extensions import db
from forms.checkout import CancelOrderForm, CheckoutForm, ProofForm
from models import (
    MAX_ADDRESSES, Address, Cart, CartItem, Order, OrderItem, Payment, Product, ProductSize, SHIPPING_METHODS,
    color_label, now_utc,
)
import midtrans_gateway as gw
from payments import ProofError, delete_proof, save_proof
from routes.addresses import save_new_address, user_addresses
from routes.cart import _require_customer

log = logging.getLogger(__name__)

order_bp = Blueprint("order", __name__)

ORDER_PREFIX = "PRN-"
ORDER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # tanpa 0/O/1/I supaya mudah dibaca

METHOD_CHOICES = [("bank_transfer", "Transfer bank"), ("midtrans", "Bayar otomatis (Midtrans Sandbox)")]

# CSP khusus halaman bayar Midtrans: hanya domain Snap Sandbox yang dibuka, tetap tanpa 'unsafe-inline'.
MIDTRANS_CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://app.sandbox.midtrans.com",
    "style-src 'self' https://app.sandbox.midtrans.com",
    "img-src 'self' data: https://*.midtrans.com",
    "connect-src 'self' https://app.sandbox.midtrans.com https://api.sandbox.midtrans.com",
    "frame-src https://app.sandbox.midtrans.com https://api.sandbox.midtrans.com",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])


class CheckoutError(Exception):
    pass


def new_order_number():
    """Nomor acak (bukan berurutan, tidak bisa ditebak), mis. PRN-7Q4K2M."""
    while True:
        number = ORDER_PREFIX + "".join(secrets.choice(ORDER_ALPHABET) for _ in range(6))
        if not db.session.execute(db.select(Order.id).filter_by(order_number=number)).first():
            return number


def _method_choices():
    return [c for c in METHOD_CHOICES if c[0] != "midtrans" or gw.enabled()]


def _cart_rows(lock=False):
    """Baris keranjang user + ukuran + produk. lock=True: kunci keranjang & product_sizes (FOR UPDATE)."""
    cart_query = db.select(Cart).filter_by(user_id=g.user.id)
    if lock:
        cart_query = cart_query.with_for_update()
    cart = db.session.execute(cart_query).scalar_one_or_none()
    if cart is None:
        return []
    items = db.session.execute(
        db.select(CartItem).filter_by(cart_id=cart.id).order_by(CartItem.id)
    ).scalars().all()
    if not items:
        return []

    size_query = (
        db.select(ProductSize)
        .where(ProductSize.id.in_([i.product_size_id for i in items]))
        .order_by(ProductSize.id)
        .options(selectinload(ProductSize.product).selectinload(Product.brand),
                 selectinload(ProductSize.product).selectinload(Product.colors))
    )
    if lock:
        size_query = size_query.with_for_update(of=ProductSize)
    sizes = {s.id: s for s in db.session.execute(size_query).scalars()}
    return [{"item": i, "size": sizes[i.product_size_id], "product": sizes[i.product_size_id].product} for i in items]


def _problem(row):
    size, product, qty = row["size"], row["product"], row["item"].quantity
    if not product.is_active:
        return f"{product.name} tidak tersedia lagi."
    if size.stock <= 0:
        return f"Stok {product.name} EU {size.size} habis."
    if qty > size.stock:
        return f"Stok {product.name} EU {size.size} tersisa {size.stock}."
    return None


def place_order(form):
    """Buat pesanan dari keranjang dalam satu transaksi. Mengembalikan Order atau CheckoutError."""
    rows = _cart_rows(lock=True)
    if not rows:
        raise CheckoutError("Keranjangmu kosong.")
    problems = [p for p in (_problem(r) for r in rows) if p]
    if problems:
        raise CheckoutError(" ".join(problems) + " Perbaiki keranjang dulu.")

    order = Order(
        user_id=g.user.id,
        order_number=new_order_number(),
        status="pending_payment",
        recipient_name=form.recipient_name.data.strip(),
        recipient_phone=form.recipient_phone.data.strip(),
        shipping_address=form.shipping_address.data.strip(),
        note=(form.note.data or "").strip() or None,
        courier=form.courier.data,
        shipping_cost=SHIPPING_METHODS[form.courier.data]["cost"],  # dari tabel server, bukan dari form (#62)
    )
    subtotal = 0
    for r in rows:
        size, product, qty = r["size"], r["product"], r["item"].quantity
        line = product.price * qty
        subtotal += line
        order.items.append(OrderItem(
            product_size_id=size.id,
            # Snapshot: nota tetap walau produk diedit/dihapus nanti
            product_name=product.name,
            size=size.size,
            color=" / ".join(color_label(k) for k in product.color_keys)[:60] or None,
            unit_price=product.price,
            quantity=qty,
            subtotal=line,
        ))
        size.stock -= qty
        db.session.delete(r["item"])
    order.subtotal = subtotal
    order.total_amount = subtotal + order.shipping_cost
    if form.method.data == "midtrans":
        # Baris pembayaran dibuat sekarang supaya metode tercatat; status dari Midtrans (bukan admin)
        order.payment = Payment(method="midtrans", status="pending", amount=order.total_amount)
    db.session.add(order)
    db.session.flush()  # CHECK stock >= 0 / UNIQUE order_number dicek di sini, masih dalam transaksi
    return order


def _own_order(order_number, lock=False):
    query = db.select(Order).filter_by(order_number=order_number, user_id=g.user.id)
    if lock:  # populate_existing: baca ulang nilai terbaru dari baris yang dikunci
        query = query.with_for_update().execution_options(populate_existing=True)
    order = db.session.execute(query).scalar_one_or_none()
    if order is None:
        abort(404)
    return order


@order_bp.route("/checkout", methods=["GET", "POST"])
def checkout():
    denied = _require_customer(url_for("order.checkout"))
    if denied:
        return denied

    form = CheckoutForm()
    form.method.choices = _method_choices()
    addresses = user_addresses(g.user.id)
    if form.validate_on_submit() and _apply_saved_address(form):
        try:
            order = place_order(form)
            saved = _save_typed_address(form)
            db.session.commit()
        except CheckoutError as e:
            db.session.rollback()
            flash(str(e), "error")
            return redirect(url_for("cart.index"))
        except IntegrityError:
            db.session.rollback()
            flash("Stok berubah saat pesanan dibuat. Periksa keranjang lalu coba lagi.", "error")
            return redirect(url_for("cart.index"))
        catat("order_created", user=g.user, order_number=order.order_number,
              total=str(order.total_amount), items=len(order.items), method=form.method.data,
              courier=order.courier, shipping_cost=str(order.shipping_cost))
        if saved is False:
            flash(f"Buku alamat sudah penuh ({MAX_ADDRESSES}), alamat ini tidak disimpan.", "info")
        flash(f"Pesanan {order.order_number} berhasil dibuat.", "success")
        return redirect(url_for("order.pay", order_number=order.order_number))

    rows = _cart_rows()
    if not rows:
        flash("Keranjangmu kosong.", "error")
        return redirect(url_for("cart.index"))
    if any(_problem(r) for r in rows):
        flash("Perbaiki item yang ditandai merah sebelum checkout.", "error")
        return redirect(url_for("cart.index"))

    if not form.is_submitted():
        if addresses:  # alamat utama terpilih otomatis
            form.address_id.data = str(addresses[0].id)
        else:  # belum punya buku alamat: isi awal dari profil, tawarkan simpan
            form.save_address.data = True
        form.recipient_name.data = g.user.name
        form.recipient_phone.data = g.user.phone or ""
        form.shipping_address.data = g.user.address or ""

    lines = [{**r, "subtotal": r["product"].price * r["item"].quantity} for r in rows]
    subtotal = sum((line["subtotal"] for line in lines), 0)
    chosen = SHIPPING_METHODS.get(form.courier.data) or SHIPPING_METHODS["store"]
    return render_template("shop/checkout.html", form=form, lines=lines, subtotal=subtotal,
                           shipping=SHIPPING_METHODS, shipping_cost=chosen["cost"],
                           addresses=addresses, max_addresses=MAX_ADDRESSES)


def _apply_saved_address(form):
    """Alamat tersimpan dipilih -> salin datanya ke form (snapshot ke orders). Hanya milik user sendiri.

    Mengembalikan False (dengan pesan di form) bila id bukan alamat milik user ini (IDOR ditolak).
    """
    if not form.uses_saved_address():
        return True
    address = db.session.execute(
        db.select(Address).filter_by(id=int(form.address_id.data) if form.address_id.data.isdigit() else -1,
                                     user_id=g.user.id)
    ).scalar_one_or_none()
    if address is None:
        form.address_id.errors = ["Alamat tidak ditemukan. Pilih alamat lain atau isi alamat baru."]
        return False
    form.recipient_name.data = address.recipient_name
    form.recipient_phone.data = address.recipient_phone
    form.shipping_address.data = address.address
    return True


def _save_typed_address(form):
    """Alamat baru + centang simpan -> masuk buku alamat. None: tidak diminta; False: buku penuh. Belum commit."""
    if form.uses_saved_address() or not form.save_address.data:
        return None
    label = (form.address_label.data or "").strip() or "Alamat"
    saved = save_new_address(g.user.id, label, form.recipient_name.data.strip(), form.recipient_phone.data.strip(),
                             form.shipping_address.data.strip())
    return False if saved is None else saved


@order_bp.route("/pesanan/<order_number>/bayar", methods=["GET", "POST"])
def pay(order_number):
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    order = _own_order(order_number)
    form = ProofForm()

    if form.validate_on_submit():
        order = _own_order(order_number, lock=True)  # kunci: dua upload bersamaan tidak saling timpa
        if order.status != "pending_payment" or (order.payment and order.payment.method == "midtrans"):
            db.session.rollback()
            flash("Bukti bayar tidak bisa dikirim untuk status pesanan ini.", "error")
            return redirect(url_for("order.pay", order_number=order_number))
        try:
            info = save_proof(form.proof.data)
        except ProofError as e:
            db.session.rollback()
            flash(str(e), "error")
            return redirect(url_for("order.pay", order_number=order_number))

        payment = order.payment
        old_file = payment.proof_filename if payment else None
        if payment is None:
            payment = Payment(order=order, method="bank_transfer")
        # Upload ulang setelah ditolak: baris yang sama dipakai lagi, keputusan lama dihapus
        for key, value in info.items():
            setattr(payment, key, value)
        payment.amount = order.total_amount
        payment.status = "pending"
        payment.rejection_reason = None
        payment.verified_by = None
        payment.verified_at = None
        payment.uploaded_at = now_utc()
        order.status = "awaiting_verification"
        db.session.add(payment)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            delete_proof(info["proof_filename"])
            raise
        if old_file:
            delete_proof(old_file)
        catat("payment_uploaded", user=g.user, order_number=order.order_number,
              size=info["proof_size"], mime=info["proof_mime"], reupload=bool(old_file))
        flash("Bukti bayar terkirim. Admin akan memeriksanya.", "success")
        return redirect(url_for("order.pay", order_number=order_number))

    if form.is_submitted() and form.errors:
        for errors in form.errors.values():
            for err in errors:
                flash(err if err != "The CSRF token is missing." else "Sesi habis, coba lagi.", "error")

    bank = {
        "name": current_app.config["BANK_NAME"],
        "account": current_app.config["BANK_ACCOUNT"],
        "holder": current_app.config["BANK_HOLDER"],
    }
    is_midtrans = bool(order.payment and order.payment.method == "midtrans")
    response = make_response(render_template(
        "shop/payment.html", order=order, form=form, cancel_form=CancelOrderForm(), bank=bank,
        is_midtrans=is_midtrans,
        midtrans_ready=is_midtrans and gw.enabled() and order.status == "pending_payment",
        snap_js=gw.SNAP_JS, client_key=gw.client_key(), expiry_minutes=gw.SNAP_EXPIRY_MINUTES,
    ))
    if is_midtrans:
        response.headers["Content-Security-Policy"] = MIDTRANS_CSP
    return response


@order_bp.route("/pesanan/<order_number>/batal", methods=["POST"])
def cancel(order_number):
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    form = CancelOrderForm()
    if not form.validate_on_submit():
        abort(400)
    order = _own_order(order_number)
    if order.status != "pending_payment":
        flash("Pesanan ini tidak bisa dibatalkan lagi.", "error")
        return redirect(url_for("order.pay", order_number=order_number))

    if order.payment and order.payment.method == "midtrans":
        blocked = _midtrans_cancel_blocked(order)
        if blocked:
            flash(blocked, "error")
            return redirect(url_for("order.pay", order_number=order_number))

    order = _own_order(order_number, lock=True)
    if order.status != "pending_payment":
        db.session.rollback()
        flash("Pesanan ini tidak bisa dibatalkan lagi.", "error")
        return redirect(url_for("order.pay", order_number=order_number))
    restock_and_cancel(order, "Dibatalkan pembeli")
    db.session.commit()
    catat("order_cancelled", user=g.user, order_number=order.order_number, by="customer")
    flash(f"Pesanan {order.order_number} dibatalkan. Stok dikembalikan.", "success")
    return redirect(url_for("order.pay", order_number=order_number))


def restock_and_cancel(order, reason):
    """Kembalikan stok (baris product_sizes dikunci, urut id) lalu tandai pesanan dibatalkan. Belum commit."""
    size_ids = sorted(i.product_size_id for i in order.items if i.product_size_id)
    sizes = {
        s.id: s for s in db.session.execute(
            db.select(ProductSize).where(ProductSize.id.in_(size_ids)).order_by(ProductSize.id).with_for_update()
        ).scalars()
    } if size_ids else {}
    for item in order.items:
        if item.product_size_id in sizes:  # ukuran yang sudah dihapus admin dilewati
            sizes[item.product_size_id].stock += item.quantity
    order.status = "cancelled"
    order.cancelled_at = now_utc()
    order.cancel_reason = reason


# ---------- Midtrans Snap Sandbox (#54) ----------

def _aware(dt):
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _midtrans_cancel_blocked(order):
    """Pesan penolakan kalau pesanan Midtrans belum boleh dibatalkan, atau None.

    Transaksi yang masih berjalan di Midtrans (mis. VA belum dibayar) bisa saja dibayar setelah pesanan
    dibatalkan; karena Server Key sengaja tanpa izin Cancel/Expire, pesanan baru boleh dibatalkan kalau
    Midtrans belum punya transaksinya dan token Snap sudah kedaluwarsa, atau transaksinya sudah gagal.
    """
    try:
        response = gw.get_status(order.order_number)
    except gw.GatewayError:
        return "Status Midtrans belum bisa dicek. Coba lagi sebentar lagi."
    if response is None:
        token_at = _aware(order.payment.uploaded_at) if order.payment.snap_token else None
        if token_at and now_utc() - token_at < timedelta(minutes=gw.SNAP_EXPIRY_MINUTES):
            return f"Halaman bayar Midtrans masih aktif. Pesanan bisa dibatalkan setelah {gw.SNAP_EXPIRY_MINUTES} menit sejak tombol bayar ditekan."
        return None
    result = gw.map_status(response)
    if result == "failed":
        return None
    sync_midtrans(order.order_number, actor=g.user, response=response)
    if result == "paid":
        return "Pembayaran Midtrans sudah lunas, pesanan tidak bisa dibatalkan."
    return "Transaksi Midtrans masih menunggu pembayaran. Selesaikan atau tunggu sampai kedaluwarsa."


def sync_midtrans(order_number, actor, response=None):
    """Ambil status dari server Midtrans lalu terapkan ke pesanan. Mengembalikan hasil singkat:
    not_midtrans | final | not_started | pending | challenge | paid | failed | mismatch.
    GatewayError diteruskan ke pemanggil. API dipanggil SEBELUM baris dikunci (jangan tahan kunci saat menunggu jaringan).
    """
    if response is None:
        response = gw.get_status(order_number)

    order = db.session.execute(
        db.select(Order).filter_by(order_number=order_number).with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    payment = order.payment
    if payment is None or payment.method != "midtrans":
        db.session.rollback()
        return "not_midtrans"
    if payment.status != "pending":
        db.session.rollback()
        return "final"

    now = now_utc()
    payment.gateway_checked_at = now
    if response is None:
        db.session.commit()
        return "not_started"

    payment.gateway_status = str(response.get("transaction_status") or "")[:30] or None
    payment.gateway_payment_type = str(response.get("payment_type") or "")[:30] or None
    payment.gateway_transaction_id = str(response.get("transaction_id") or "")[:64] or None
    result = gw.map_status(response)

    if result == "paid":
        if not gw.matches_order(response, order):
            db.session.commit()
            log.warning("Midtrans mismatch order=%s", order_number)
            catat("payment_midtrans_mismatch", user=actor, order_number=order_number,
                  gross_amount=str(response.get("gross_amount")))
            return "mismatch"
        payment.status = "verified"
        payment.verified_at = now
        payment.uploaded_at = payment.uploaded_at or now
        late = order.status == "cancelled"
        if order.status == "pending_payment":
            order.status = "paid"
            order.paid_at = now
        db.session.commit()
        catat("payment_midtrans_paid", user=actor, order_number=order_number, amount=str(payment.amount),
              payment_type=payment.gateway_payment_type, after_cancel=late)
        return "paid"

    if result == "failed":
        payment.status = "rejected"
        payment.rejection_reason = f"Transaksi Midtrans {payment.gateway_status or 'gagal'}"
        if order.status == "pending_payment":
            restock_and_cancel(order, f"Pembayaran Midtrans {payment.gateway_status or 'gagal'}")
        db.session.commit()
        catat("payment_midtrans_failed", user=actor, order_number=order_number, status=payment.gateway_status)
        return "failed"

    db.session.commit()
    return result  # pending | challenge


MIDTRANS_MESSAGES = {
    "paid": ("Pembayaran diterima Midtrans. Pesanan berstatus Dibayar.", "success"),
    "pending": ("Midtrans: menunggu pembayaran. Selesaikan pembayaran lalu cek status lagi.", "info"),
    "challenge": ("Midtrans menahan transaksi untuk pemeriksaan. Cek lagi nanti.", "info"),
    "not_started": ("Belum ada pembayaran di Midtrans. Tekan Bayar sekarang dan pilih metode.", "info"),
    "failed": ("Transaksi Midtrans gagal/kedaluwarsa. Pesanan dibatalkan dan stok dikembalikan.", "error"),
    "mismatch": ("Data transaksi Midtrans tidak cocok dengan pesanan. Admin akan memeriksa.", "error"),
    "final": ("Status pembayaran sudah final.", "info"),
    "not_midtrans": ("Pesanan ini tidak memakai Midtrans.", "error"),
}


@order_bp.route("/pesanan/<order_number>/midtrans/token", methods=["POST"])
def midtrans_token(order_number):
    """Snap token (JSON) untuk popup pembayaran. CSRF lewat header X-CSRFToken (dicek Flask-WTF)."""
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    order = _own_order(order_number, lock=True)
    payment = order.payment
    if not gw.enabled() or payment is None or payment.method != "midtrans" or order.status != "pending_payment":
        db.session.rollback()
        return jsonify({"error": "Pembayaran Midtrans tidak tersedia untuk pesanan ini."}), 400
    if payment.snap_token:  # Midtrans menolak order_id yang sama dua kali: pakai token yang sudah ada
        token = payment.snap_token
        db.session.rollback()
        return jsonify({"token": token})
    try:
        token = gw.create_token(order)
    except gw.GatewayError:
        db.session.rollback()
        return jsonify({"error": "Midtrans sedang tidak bisa dihubungi. Coba lagi sebentar lagi."}), 502
    payment.snap_token = token[:100]
    payment.uploaded_at = now_utc()  # waktu token dibuat (dipakai aturan batal)
    db.session.commit()
    catat("payment_midtrans_created", user=g.user, order_number=order.order_number, amount=str(order.total_amount))
    return jsonify({"token": token})


@order_bp.route("/pesanan/<order_number>/midtrans/cek", methods=["POST"])
def midtrans_check(order_number):
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    form = CancelOrderForm()  # hanya untuk validasi CSRF
    if not form.validate_on_submit():
        abort(400)
    _own_order(order_number)  # 404 kalau bukan milik user
    try:
        result = sync_midtrans(order_number, actor=g.user)
    except gw.GatewayError:
        db.session.rollback()
        flash("Midtrans sedang tidak bisa dihubungi. Coba lagi sebentar lagi.", "error")
        return redirect(url_for("order.pay", order_number=order_number))
    message, category = MIDTRANS_MESSAGES.get(result, ("Status diperbarui.", "info"))
    flash(message, category)
    return redirect(url_for("order.pay", order_number=order_number))
