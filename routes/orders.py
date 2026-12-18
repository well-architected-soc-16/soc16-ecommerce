"""Pesanan saya 3.06 + Detail pesanan 3.07 (issue #56).

Semua query dibatasi user_id pemilik: pesanan/bukti milik orang lain = 404 (bukan 403, supaya
keberadaan nomor pesanan orang lain tidak bocor). Tab & halaman divalidasi whitelist.
Route ditempel ke order_bp (routes/checkout.py) supaya endpoint tetap satu keluarga "order.*".
"""
import os

from flask import abort, current_app, flash, g, make_response, redirect, render_template, request, send_file, url_for
from sqlalchemy.orm import selectinload

from audit import catat
from extensions import db
from forms.checkout import ReceivedForm
from models import Order, OrderItem, ProductSize, now_utc
from payments import proof_path
from routes.checkout import _own_order, order_bp

PER_PAGE = 10
TABS = {
    "semua": ("Semua", None),
    "menunggu": ("Menunggu pembayaran", ("pending_payment",)),
    "diproses": ("Diproses", ("awaiting_verification", "paid")),
    "dikirim": ("Dikirim", ("shipped",)),
    "selesai": ("Selesai", ("completed",)),
    "dibatalkan": ("Dibatalkan", ("cancelled",)),
}


def _require_customer(back_to):
    """Tamu -> Masuk; admin -> dashboard (admin tidak punya pesanan belanja)."""
    if g.user is None:
        flash("Masuk dulu untuk melihat pesananmu.", "error")
        return redirect(url_for("auth.login", next=back_to))
    if g.user.is_admin:
        flash("Akun admin tidak punya pesanan belanja. Lihat menu Verifikasi pembayaran.", "info")
        return redirect(url_for("admin.dashboard"))
    return None


def _with_details(query):
    return query.options(
        selectinload(Order.items).selectinload(OrderItem.product_size).selectinload(ProductSize.product),
        selectinload(Order.payment),
    )


@order_bp.route("/pesanan")
def list_orders():
    denied = _require_customer(url_for("order.list_orders"))
    if denied:
        return denied

    tab = request.args.get("status", "semua")
    if tab not in TABS:
        tab = "semua"
    page = max(request.args.get("page", 1, type=int) or 1, 1)

    query = db.select(Order).where(Order.user_id == g.user.id)
    statuses = TABS[tab][1]
    if statuses:
        query = query.where(Order.status.in_(statuses))
    query = _with_details(query.order_by(Order.created_at.desc(), Order.id.desc()))
    pagination = db.paginate(query, page=page, per_page=PER_PAGE, error_out=False)
    if pagination.pages and page > pagination.pages:
        pagination = db.paginate(query, page=pagination.pages, per_page=PER_PAGE, error_out=False)

    return render_template(
        "shop/orders.html",
        orders=pagination.items,
        pagination=pagination,
        tab=tab,
        tabs=[(key, label) for key, (label, _s) in TABS.items()],
    )


def _timeline(order):
    """Langkah 3.07: [(label, waktu|None, keadaan, keterangan)]; keadaan: done | now | todo."""
    payment = order.payment
    midtrans = bool(payment and payment.method == "midtrans")
    proof_sent = bool(payment and not midtrans and payment.proof_filename and payment.status in ("pending", "verified"))
    steps = [
        ("Pesanan dibuat", order.created_at, True, ""),
        (
            "Pembayaran" if midtrans else "Bukti dikirim",
            order.paid_at if midtrans else (payment.uploaded_at if proof_sent else None),
            (order.paid_at is not None) if midtrans else proof_sent,
            "ditolak, upload ulang" if payment and payment.status == "rejected" and not midtrans else "",
        ),
        ("Lunas" if midtrans else "Diverifikasi admin", order.paid_at, order.paid_at is not None, ""),
        ("Dikirim", order.shipped_at, order.shipped_at is not None, ""),
        ("Selesai", order.completed_at, order.completed_at is not None, ""),
    ]
    result, current_marked = [], False
    for label, when, done, note in steps:
        if done:
            state = "done"
        elif not current_marked and order.status != "cancelled":
            state, current_marked = "now", True
            note = note or "menunggu"
        else:
            state = "todo"
        result.append((label, when if done else None, state, note))
    return result


@order_bp.route("/pesanan/<order_number>")
def order_detail(order_number):
    denied = _require_customer(url_for("order.order_detail", order_number=order_number))
    if denied:
        return denied
    order = db.session.execute(
        _with_details(db.select(Order).filter_by(order_number=order_number, user_id=g.user.id))
    ).scalar_one_or_none()
    if order is None:
        abort(404)
    return render_template("shop/order_detail.html", order=order, steps=_timeline(order))


# Nota hanya untuk pesanan yang pembayarannya sudah diterima (#75)
INVOICE_STATUSES = ("paid", "shipped", "completed")
PAYMENT_LABELS = {"bank_transfer": "Transfer bank", "ewallet": "E-wallet", "midtrans": "Midtrans Sandbox"}


def render_invoice(order, back_url):
    """Nota A4 (Figma 3.15), dipakai route customer & admin. Data dari snapshot orders/order_items."""
    if order.status not in INVOICE_STATUSES:
        abort(404)
    config = current_app.config
    store = {key: config.get(f"STORE_{key.upper()}", "") for key in ("address", "phone", "site")}
    response = make_response(render_template(
        "shop/invoice.html", order=order, payment=order.payment, back_url=back_url, store=store,
        payment_labels=PAYMENT_LABELS,
    ))
    response.headers["Cache-Control"] = "private, no-store"  # berisi data pribadi penerima
    return response


@order_bp.route("/pesanan/<order_number>/nota")
def order_invoice(order_number):
    denied = _require_customer(url_for("order.order_invoice", order_number=order_number))
    if denied:
        return denied
    order = db.session.execute(
        db.select(Order).filter_by(order_number=order_number, user_id=g.user.id)
        .options(selectinload(Order.items), selectinload(Order.payment), selectinload(Order.user))
    ).scalar_one_or_none()
    if order is None:
        abort(404)
    return render_invoice(order, url_for("order.order_detail", order_number=order.order_number))


@order_bp.route("/pesanan/<order_number>/bukti")
def order_proof(order_number):
    """Bukti transfer milik sendiri (pemilik pesanan saja). Admin memakai route admin."""
    denied = _require_customer(url_for("order.order_detail", order_number=order_number))
    if denied:
        return denied
    order = _own_order(order_number)  # 404 kalau bukan milik user
    payment = order.payment
    path = proof_path(payment.proof_filename) if payment else None
    if path is None or not os.path.isfile(path):
        abort(404)
    ext = os.path.splitext(payment.proof_filename)[1]
    response = send_file(path, mimetype=payment.proof_mime or "application/octet-stream",
                         download_name=f"bukti-{order.order_number}{ext}", max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@order_bp.route("/pesanan/<order_number>/diterima", methods=["POST"])
def confirm_received(order_number):
    """Customer menandai pesanan Dikirim -> Selesai (#66). Hanya pemilik, hanya dari status shipped."""
    if g.user is not None and g.user.is_admin:  # admin memakai halaman kelola pesanan, bukan route customer
        catat("access_denied", user=g.user, path=request.path)
        abort(403)
    denied = _require_customer(url_for("order.order_detail", order_number=order_number))
    if denied:
        return denied
    if not ReceivedForm().validate_on_submit():
        abort(400)
    back = request.form.get("dari") == "daftar"
    target = url_for("order.list_orders", status="selesai") if back else url_for("order.order_detail", order_number=order_number)

    order = _own_order(order_number, lock=True)  # 404 kalau bukan milik user; baris dikunci, status dibaca ulang
    if order.status != "shipped":
        db.session.rollback()
        flash("Pesanan ini belum dikirim atau sudah selesai.", "error")
        return redirect(target)
    order.status = "completed"
    order.completed_at = now_utc()
    db.session.commit()
    catat("order_status_changed", user=g.user, order_number=order.order_number,
          status_from="shipped", status_to="completed", by="customer")
    flash(f"Terima kasih! Pesanan {order.order_number} selesai. Yuk beri ulasan.", "success")
    return redirect(target)
