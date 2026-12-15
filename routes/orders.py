"""Pesanan saya 3.06 + Detail pesanan 3.07 (issue #56).

Semua query dibatasi user_id pemilik: pesanan/bukti milik orang lain = 404 (bukan 403, supaya
keberadaan nomor pesanan orang lain tidak bocor). Tab & halaman divalidasi whitelist.
Route ditempel ke order_bp (routes/checkout.py) supaya endpoint tetap satu keluarga "order.*".
"""
import os

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from sqlalchemy.orm import selectinload

from extensions import db
from models import Order, OrderItem, ProductSize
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
