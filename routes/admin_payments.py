"""Admin: verifikasi pembayaran 4.04 + periksa bukti 4.05 (issue #37).

Semua route memakai admin_bp, jadi ikut dijaga require_admin (customer -> 403 + access_denied).
File bukti hanya bisa diambil lewat route di sini (bukan /static), dengan header no-store.
Terima/tolak: baris pesanan dikunci (FOR UPDATE) dan status dicek ulang, supaya dua admin yang
menekan tombol bersamaan tidak menghasilkan keputusan ganda.
"""
import os
from datetime import timedelta, timezone

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from sqlalchemy.orm import selectinload

from audit import catat
from extensions import db
from forms.checkout import RejectPaymentForm, VerifyPaymentForm
from models import Order, Payment, now_utc
from payments import proof_path
from routes.admin import admin_bp

TABS = {"menunggu": "pending", "terverifikasi": "verified", "ditolak": "rejected"}
TAB_LABELS = {"menunggu": "Menunggu", "terverifikasi": "Terverifikasi", "ditolak": "Ditolak"}
LATE_HOURS = 6     # Figma 4.04: merah = menunggu lebih dari 6 jam
LIST_LIMIT = 100


def _payment(payment_id, lock=False):
    query = db.select(Payment).filter_by(id=payment_id).options(
        selectinload(Payment.order).selectinload(Order.items),
        selectinload(Payment.order).selectinload(Order.user),
        selectinload(Payment.verifier),
    )
    payment = db.session.execute(query).scalar_one_or_none()
    if payment is None:
        abort(404)
    if lock:
        db.session.execute(
            db.select(Order.id).filter_by(id=payment.order_id).with_for_update()
        )
        db.session.refresh(payment)
        db.session.refresh(payment.order)
    return payment


@admin_bp.route("/pembayaran")
def payment_list():
    tab = request.args.get("status", "menunggu")
    if tab not in TABS:
        tab = "menunggu"

    counts = dict(db.session.execute(
        db.select(Payment.status, db.func.count(Payment.id)).group_by(Payment.status)
    ).all())
    query = (
        db.select(Payment)
        .where(Payment.status == TABS[tab])
        .options(selectinload(Payment.order).selectinload(Order.user))
        .order_by(Payment.uploaded_at.asc() if tab == "menunggu" else Payment.uploaded_at.desc())
        .limit(LIST_LIMIT)
    )
    payments = db.session.execute(query).scalars().all()
    late_before = now_utc() - timedelta(hours=LATE_HOURS)
    late_ids = {
        p.id for p in payments
        if p.status == "pending" and (p.uploaded_at if p.uploaded_at.tzinfo else p.uploaded_at.replace(tzinfo=timezone.utc)) < late_before
    }
    oldest = db.session.scalar(db.select(db.func.min(Payment.uploaded_at)).where(Payment.status == "pending"))
    return render_template(
        "admin/payment_list.html",
        payments=payments,
        tab=tab,
        tabs=[(key, TAB_LABELS[key], counts.get(status, 0)) for key, status in TABS.items()],
        pending=counts.get("pending", 0),
        oldest=oldest,
        late_ids=late_ids,
        late_hours=LATE_HOURS,
    )


@admin_bp.route("/pembayaran/<int:payment_id>")
def payment_detail(payment_id):
    payment = _payment(payment_id)
    return render_template(
        "admin/payment_detail.html",
        payment=payment,
        order=payment.order,
        verify_form=VerifyPaymentForm(),
        reject_form=RejectPaymentForm(),
        can_decide=payment.status == "pending" and payment.order.status == "awaiting_verification",
    )


@admin_bp.route("/pembayaran/<int:payment_id>/bukti")
def payment_proof(payment_id):
    payment = db.session.get(Payment, payment_id) or abort(404)
    path = proof_path(payment.proof_filename)
    if path is None or not os.path.isfile(path):
        abort(404)
    ext = os.path.splitext(payment.proof_filename)[1]
    response = send_file(
        path,
        mimetype=payment.proof_mime or "application/octet-stream",
        download_name=f"bukti-{payment.order.order_number}{ext}",
        max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@admin_bp.route("/pembayaran/<int:payment_id>/terima", methods=["POST"])
def payment_verify(payment_id):
    form = VerifyPaymentForm()
    if not form.validate_on_submit():
        abort(400)
    payment = _payment(payment_id, lock=True)
    order = payment.order
    if payment.status != "pending" or order.status != "awaiting_verification":
        db.session.rollback()
        flash("Pembayaran ini sudah diputuskan sebelumnya.", "error")
        return redirect(url_for("admin.payment_detail", payment_id=payment_id))

    now = now_utc()
    payment.status = "verified"
    payment.verified_by = g.user.id
    payment.verified_at = now
    order.status = "paid"
    order.paid_at = now
    db.session.commit()
    catat("payment_verified", user=g.user, order_number=order.order_number, amount=str(payment.amount))
    flash(f"Pembayaran {order.order_number} diterima. Status pesanan: Dibayar.", "success")
    return redirect(url_for("admin.payment_list"))


@admin_bp.route("/pembayaran/<int:payment_id>/tolak", methods=["POST"])
def payment_reject(payment_id):
    form = RejectPaymentForm()
    payment = _payment(payment_id, lock=form.validate_on_submit())
    order = payment.order
    if not form.validate_on_submit():
        db.session.rollback()
        for errors in form.errors.values():
            for err in errors:
                flash(err, "error")
        return redirect(url_for("admin.payment_detail", payment_id=payment_id))
    if payment.status != "pending" or order.status != "awaiting_verification":
        db.session.rollback()
        flash("Pembayaran ini sudah diputuskan sebelumnya.", "error")
        return redirect(url_for("admin.payment_detail", payment_id=payment_id))

    reason = form.reason.data.strip()
    payment.status = "rejected"
    payment.rejection_reason = reason
    payment.verified_by = g.user.id
    payment.verified_at = now_utc()
    order.status = "pending_payment"  # customer bisa upload ulang
    db.session.commit()
    catat("payment_rejected", user=g.user, order_number=order.order_number, reason=reason[:200])
    flash(f"Pembayaran {order.order_number} ditolak. Customer bisa upload ulang.", "success")
    return redirect(url_for("admin.payment_list"))
