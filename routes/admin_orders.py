"""Admin: daftar pesanan 4.02 + detail & ubah status 4.03 (issue #58).

Semua route memakai admin_bp, jadi ikut dijaga require_admin (customer -> 403 + access_denied).
Status hanya maju satu langkah (paid -> shipped -> completed); pending_payment dan
awaiting_verification diubah lewat alur pembayaran, bukan dari sini. Batal hanya sebelum dikirim,
dengan alasan, stok dikembalikan. Baris pesanan dikunci (FOR UPDATE) dan status dicek ulang supaya
dua admin yang menekan tombol bersamaan tidak menghasilkan perubahan ganda.
"""
from flask import abort, flash, g, redirect, render_template, request, url_for
from sqlalchemy.orm import selectinload

from audit import catat
from extensions import db
from forms.checkout import AdminCancelOrderForm, OrderStatusForm
from models import SHIPPING_METHODS, Order, OrderItem, Payment, User, now_utc
from routes.admin import admin_bp
from routes.checkout import _midtrans_cancel_blocked, restock_and_cancel
from routes.orders import INVOICE_STATUSES, render_invoice

PER_PAGE = 20
SEARCH_MAX = 100
TABS = {
    "semua": ("Semua", None),
    "menunggu-bayar": ("Menunggu bayar", "pending_payment"),
    "menunggu-verifikasi": ("Menunggu verifikasi", "awaiting_verification"),
    "dibayar": ("Dibayar", "paid"),
    "dikirim": ("Dikirim", "shipped"),
    "selesai": ("Selesai", "completed"),
    "dibatalkan": ("Dibatalkan", "cancelled"),
}
# Satu-satunya perpindahan yang boleh dilakukan admin dari halaman ini (tidak bisa lompat/mundur)
NEXT_STATUS = {"paid": "shipped", "shipped": "completed"}
TIME_FIELD = {"shipped": "shipped_at", "completed": "completed_at"}
CANCELLABLE = ("pending_payment", "awaiting_verification", "paid")  # Figma 4.03: batal hanya sebelum dikirim
FLOW = ("pending_payment", "paid", "shipped", "completed")          # rantai di panel "Ubah status"


def _order(order_number, lock=False):
    query = db.select(Order).filter_by(order_number=order_number).options(
        selectinload(Order.items).selectinload(OrderItem.product_size),
        selectinload(Order.user),
        selectinload(Order.payment).selectinload(Payment.verifier),
    )
    if lock:
        query = query.with_for_update(of=Order).execution_options(populate_existing=True)
    order = db.session.execute(query).scalar_one_or_none()
    if order is None:
        abort(404)
    return order


def _history(order):
    """Riwayat status 4.03: [(waktu, teks)] urut waktu; hanya langkah yang sudah terjadi."""
    payment = order.payment
    events = [(order.created_at, "Pesanan dibuat")]
    if payment and payment.method != "midtrans" and payment.proof_filename:
        events.append((payment.uploaded_at, "Bukti diunggah"))
    if payment and payment.status == "rejected" and payment.verified_at:
        events.append((payment.verified_at, "Bukti ditolak"))
    if order.paid_at:
        events.append((order.paid_at, "Dibayar (Midtrans)" if payment and payment.method == "midtrans" else "Dibayar (diverifikasi)"))
    if order.shipped_at:
        events.append((order.shipped_at, "Dikirim"))
    if order.completed_at:
        events.append((order.completed_at, "Selesai"))
    if order.cancelled_at:
        events.append((order.cancelled_at, "Dibatalkan"))
    return events


@admin_bp.route("/pesanan")
def order_list():
    tab = request.args.get("status", "semua")
    if tab not in TABS:
        tab = "semua"
    q = (request.args.get("q") or "").strip()[:SEARCH_MAX]
    page = max(request.args.get("page", 1, type=int) or 1, 1)

    counts = dict(db.session.execute(db.select(Order.status, db.func.count(Order.id)).group_by(Order.status)).all())
    query = db.select(Order).join(User, User.id == Order.user_id)
    status = TABS[tab][1]
    if status:
        query = query.where(Order.status == status)
    if q:
        query = query.where(db.or_(
            Order.order_number.icontains(q, autoescape=True),
            User.email.icontains(q, autoescape=True),
        ))
    query = query.options(selectinload(Order.user), selectinload(Order.items)).order_by(
        Order.created_at.desc(), Order.id.desc()
    )
    pagination = db.paginate(query, page=page, per_page=PER_PAGE, error_out=False)
    if pagination.pages and page > pagination.pages:
        pagination = db.paginate(query, page=pagination.pages, per_page=PER_PAGE, error_out=False)

    return render_template(
        "admin/order_list.html",
        orders=pagination.items,
        pagination=pagination,
        tab=tab,
        q=q,
        tabs=[(key, label, sum(counts.values()) if s is None else counts.get(s, 0)) for key, (label, s) in TABS.items()],
        total=sum(counts.values()),
        to_ship=counts.get("paid", 0),
        to_verify=counts.get("awaiting_verification", 0),
    )


@admin_bp.route("/pesanan/<order_number>")
def order_detail(order_number):
    order = _order(order_number)
    next_status = NEXT_STATUS.get(order.status)
    status_form = OrderStatusForm()
    if next_status:
        status_form.next_status.data = next_status
    return render_template(
        "admin/order_detail.html",
        order=order,
        payment=order.payment,
        next_status=next_status,
        status_form=status_form,
        cancel_form=AdminCancelOrderForm(),
        can_cancel=order.status in CANCELLABLE,
        flow=FLOW,
        history=_history(order),
        shipping=SHIPPING_METHODS.get(order.courier),
        has_invoice=order.status in INVOICE_STATUSES,
    )


@admin_bp.route("/pesanan/<order_number>/nota")
def order_invoice(order_number):
    order = _order(order_number)
    return render_invoice(order, url_for("admin.order_detail", order_number=order.order_number))


@admin_bp.route("/pesanan/<order_number>/status", methods=["POST"])
def order_status(order_number):
    form = OrderStatusForm()
    back = url_for("admin.order_detail", order_number=order_number)
    if not form.validate_on_submit():
        if not form.next_status.data:
            abort(400)
        for err in form.tracking_number.errors:  # format resi salah
            flash(err, "error")
        return redirect(back)
    wanted = form.next_status.data
    order = _order(order_number, lock=True)
    old = order.status
    if NEXT_STATUS.get(old) != wanted:
        db.session.rollback()
        catat("order_status_rejected", user=g.user, order_number=order.order_number, status_from=old, status_to=wanted[:30])
        flash("Status tidak bisa diubah ke sana. Status hanya maju satu langkah: Dibayar → Dikirim → Selesai.", "error")
        return redirect(back)

    detail = {}
    if wanted == "shipped":
        tracking = form.tracking_number.data or None
        method = SHIPPING_METHODS.get(order.courier)
        if method and method["tracking"] and not tracking:
            db.session.rollback()
            flash(f"Isi no. resi {method['label']} sebelum menandai Dikirim.", "error")
            return redirect(back)
        order.tracking_number = tracking
        detail = {"courier": order.courier, "tracking_number": tracking}

    order.status = wanted
    setattr(order, TIME_FIELD[wanted], now_utc())
    db.session.commit()
    catat("order_status_changed", user=g.user, order_number=order.order_number, status_from=old, status_to=wanted, **detail)
    label = "Dikirim" if wanted == "shipped" else "Selesai"
    flash(f"Status {order.order_number} diubah ke {label}.", "success")
    return redirect(url_for("admin.order_detail", order_number=order.order_number))


@admin_bp.route("/pesanan/<order_number>/batal", methods=["POST"])
def order_cancel(order_number):
    form = AdminCancelOrderForm()
    back = url_for("admin.order_detail", order_number=order_number)
    if not form.validate_on_submit():  # token CSRF salah sudah ditolak CSRFProtect (400) sebelum sampai sini
        for errors in form.errors.values():
            for err in errors:
                flash(err, "error")
        return redirect(back)

    order = _order(order_number)
    if order.status not in CANCELLABLE:
        flash("Pesanan yang sudah dikirim/selesai/dibatalkan tidak bisa dibatalkan.", "error")
        return redirect(back)
    payment = order.payment
    # Midtrans yang belum lunas: transaksi di Midtrans masih bisa dibayar setelah dibatalkan (sama dengan aturan customer)
    if payment and payment.method == "midtrans" and order.status == "pending_payment":
        blocked = _midtrans_cancel_blocked(order)
        if blocked:
            flash(blocked, "error")
            return redirect(back)

    order = _order(order_number, lock=True)
    old = order.status
    if old not in CANCELLABLE:
        db.session.rollback()
        flash("Pesanan yang sudah dikirim/selesai/dibatalkan tidak bisa dibatalkan.", "error")
        return redirect(back)

    reason = form.reason.data.strip()
    payment = order.payment
    if payment and payment.method != "midtrans" and payment.status == "pending":
        # bukti yang belum diperiksa keluar dari antrean verifikasi
        payment.status = "rejected"
        payment.rejection_reason = "Pesanan dibatalkan admin"
        payment.verified_by = g.user.id
        payment.verified_at = now_utc()
    restock_and_cancel(order, reason)
    db.session.commit()
    catat("order_cancelled", user=g.user, order_number=order.order_number, by="admin",
          status_from=old, reason=reason[:200])
    note = " Dana customer dikembalikan manual di luar sistem." if old == "paid" else ""
    flash(f"Pesanan {order.order_number} dibatalkan. Stok dikembalikan.{note}", "success")
    return redirect(back)
