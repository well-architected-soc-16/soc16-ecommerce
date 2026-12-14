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
import secrets

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, url_for
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from audit import catat
from extensions import db
from forms.checkout import CancelOrderForm, CheckoutForm, ProofForm
from models import Cart, CartItem, Order, OrderItem, Payment, Product, ProductSize, color_label, now_utc
from payments import ProofError, delete_proof, save_proof
from routes.cart import _require_customer

order_bp = Blueprint("order", __name__)

ORDER_PREFIX = "PRN-"
ORDER_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # tanpa 0/O/1/I supaya mudah dibaca


class CheckoutError(Exception):
    pass


def new_order_number():
    """Nomor acak (bukan berurutan, tidak bisa ditebak), mis. PRN-7Q4K2M."""
    while True:
        number = ORDER_PREFIX + "".join(secrets.choice(ORDER_ALPHABET) for _ in range(6))
        if not db.session.execute(db.select(Order.id).filter_by(order_number=number)).first():
            return number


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
        shipping_cost=0,  # "Dikonfirmasi admin" (Figma 3.04)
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
    if form.validate_on_submit():
        try:
            order = place_order(form)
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
              total=str(order.total_amount), items=len(order.items))
        flash(f"Pesanan {order.order_number} berhasil dibuat.", "success")
        return redirect(url_for("order.pay", order_number=order.order_number))

    rows = _cart_rows()
    if not rows:
        flash("Keranjangmu kosong.", "error")
        return redirect(url_for("cart.index"))
    if any(_problem(r) for r in rows):
        flash("Perbaiki item yang ditandai merah sebelum checkout.", "error")
        return redirect(url_for("cart.index"))

    if not form.is_submitted():  # isi awal dari profil
        form.recipient_name.data = g.user.name
        form.recipient_phone.data = g.user.phone or ""
        form.shipping_address.data = g.user.address or ""

    lines = [{**r, "subtotal": r["product"].price * r["item"].quantity} for r in rows]
    subtotal = sum((line["subtotal"] for line in lines), 0)
    return render_template("shop/checkout.html", form=form, lines=lines, subtotal=subtotal)


@order_bp.route("/pesanan/<order_number>/bayar", methods=["GET", "POST"])
def pay(order_number):
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    order = _own_order(order_number)
    form = ProofForm()

    if form.validate_on_submit():
        order = _own_order(order_number, lock=True)  # kunci: dua upload bersamaan tidak saling timpa
        if order.status != "pending_payment":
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
    return render_template("shop/payment.html", order=order, form=form, cancel_form=CancelOrderForm(), bank=bank)


@order_bp.route("/pesanan/<order_number>/batal", methods=["POST"])
def cancel(order_number):
    denied = _require_customer(url_for("order.pay", order_number=order_number))
    if denied:
        return denied
    form = CancelOrderForm()
    if not form.validate_on_submit():
        abort(400)
    order = _own_order(order_number, lock=True)
    if order.status != "pending_payment":
        db.session.rollback()
        flash("Pesanan ini tidak bisa dibatalkan lagi.", "error")
        return redirect(url_for("order.pay", order_number=order_number))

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
    order.cancel_reason = "Dibatalkan pembeli"
    db.session.commit()
    catat("order_cancelled", user=g.user, order_number=order.order_number, by="customer")
    flash(f"Pesanan {order.order_number} dibatalkan. Stok dikembalikan.", "success")
    return redirect(url_for("order.pay", order_number=order_number))
