"""Admin: kelola user 4.06 + hapus akun 4.07 (issue #68).

Semua route memakai admin_bp, jadi ikut dijaga require_admin (customer -> 403 + access_denied).
Aksi mengubah data hanya POST + CSRF. Baris user dikunci (FOR UPDATE) dan keadaannya dicek ulang.
Admin tidak bisa menonaktifkan / menghapus akunnya sendiri, dan juga tidak bisa menonaktifkan / mengaktifkan /
menghapus akun ADMIN lain dari web (least privilege: satu akun admin yang dibobol tidak bisa mengunci admin lain).
Akun admin hanya diubah lewat CLI server (`flask nonaktifkan-admin` / `flask aktifkan-admin`). Buka kunci tetap boleh.
Hapus akun = anonimisasi (CLAUDE.md): baris user & pesanannya tetap ada untuk laporan transaksi,
data pribadi dikosongkan, keranjang + buku alamat + wishlist dihapus, akun tidak bisa login lagi.
Audit log tidak menyimpan data pribadi korban, cukup id & role.
"""
import secrets

from flask import abort, flash, g, redirect, render_template, request, url_for

from audit import catat
from extensions import db
from forms.admin_user import UserActionForm
from models import Address, Cart, CartItem, Order, User, WishlistItem, now_utc
from routes.admin import admin_bp
from routes.auth import MAX_FAILED

PER_PAGE = 20
SEARCH_MAX = 100
DELETED_DOMAIN = "@deleted.invalid"
DELETED_NAME = "Akun dihapus"
TABS = {
    "semua": "Semua",
    "customer": "Customer",
    "admin": "Admin",
    "nonaktif": "Nonaktif",
    "terkunci": "Terkunci",
}


def _not_deleted():
    return ~User.email.endswith(DELETED_DOMAIN)


def _locked():
    return db.and_(User.locked_until.isnot(None), User.locked_until > now_utc())


def _tab_filter(tab):
    return {
        "customer": User.role == "customer",
        "admin": User.role == "admin",
        "nonaktif": User.is_active.is_(False),
        "terkunci": _locked(),
    }.get(tab)


def status_of(user):
    """active | inactive | locked (bukan kolom DB). Nonaktif menang atas terkunci."""
    if not user.is_active:
        return "inactive"
    if user.is_locked():
        return "locked"
    return "active"


def _user(user_id, lock=False):
    query = db.select(User).filter_by(id=user_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    user = db.session.execute(query).scalar_one_or_none()
    if user is None or user.email.endswith(DELETED_DOMAIN):
        abort(404)
    return user


def _back():
    """Kembali ke daftar dengan tab/cari yang sama (nilai dari form tersembunyi, divalidasi whitelist)."""
    tab = request.form.get("tab", "semua")
    q = (request.form.get("q") or "").strip()[:SEARCH_MAX]
    return redirect(url_for("admin.user_list", status=tab if tab in TABS and tab != "semua" else None, q=q or None))


def _check_form():
    if not UserActionForm().validate_on_submit():
        abort(400)


def _not_self(user, action):
    if user.id == g.user.id:
        db.session.rollback()
        catat("user_action_rejected", user=g.user, action=action, reason="self")
        flash("Kamu tidak bisa menonaktifkan atau menghapus akunmu sendiri.", "error")
        return False
    return True


def _not_admin_target(user, action):
    """Akun admin lain tidak boleh dinonaktifkan/diaktifkan/dihapus lewat web -> 403 + audit."""
    if user.is_admin:
        db.session.rollback()
        catat("user_action_rejected", user=g.user, action=action, reason="target_admin", target_user_id=user.id)
        abort(403)


@admin_bp.route("/user")
def user_list():
    tab = request.args.get("status", "semua")
    if tab not in TABS:
        tab = "semua"
    q = (request.args.get("q") or "").strip()[:SEARCH_MAX]
    page = max(request.args.get("page", 1, type=int) or 1, 1)

    base = db.select(db.func.count(User.id)).where(_not_deleted())
    counts = {key: db.session.scalar(base.where(f) if f is not None else base) or 0
              for key, f in ((k, _tab_filter(k)) for k in TABS)}
    deleted = db.session.scalar(db.select(db.func.count(User.id)).where(~_not_deleted())) or 0

    query = db.select(User).where(_not_deleted())
    if _tab_filter(tab) is not None:
        query = query.where(_tab_filter(tab))
    if q:
        query = query.where(db.or_(User.name.icontains(q, autoescape=True), User.email.icontains(q, autoescape=True)))
    # admin dulu, lalu login terakhir terbaru
    query = query.order_by((User.role == "admin").desc(), User.last_login_at.desc().nulls_last(), User.id)
    pagination = db.paginate(query, page=page, per_page=PER_PAGE, error_out=False)
    if pagination.pages and page > pagination.pages:
        pagination = db.paginate(query, page=pagination.pages, per_page=PER_PAGE, error_out=False)

    return render_template(
        "admin/user_list.html",
        users=pagination.items,
        pagination=pagination,
        tab=tab,
        q=q,
        tabs=[(key, label, counts[key]) for key, label in TABS.items()],
        counts=counts,
        deleted=deleted,
        status_of=status_of,
        max_failed=MAX_FAILED,
        form=UserActionForm(),
    )


@admin_bp.route("/user/<int:user_id>/nonaktifkan", methods=["POST"])
def user_deactivate(user_id):
    _check_form()
    user = _user(user_id, lock=True)
    if user.id != g.user.id:
        _not_admin_target(user, "deactivate")
    if not _not_self(user, "deactivate"):
        return _back()
    if user.is_active:
        user.is_active = False
        db.session.commit()
        catat("user_deactivated", user=g.user, target_user_id=user.id, target_role=user.role)
        flash(f"Akun {user.name} dinonaktifkan. Sesi yang sedang login langsung keluar.", "success")
    else:
        db.session.rollback()
        flash(f"Akun {user.name} sudah nonaktif.", "info")
    return _back()


@admin_bp.route("/user/<int:user_id>/aktifkan", methods=["POST"])
def user_activate(user_id):
    _check_form()
    user = _user(user_id, lock=True)
    if user.id != g.user.id:
        _not_admin_target(user, "activate")
    if not user.is_active:
        user.is_active = True
        db.session.commit()
        catat("user_activated", user=g.user, target_user_id=user.id, target_role=user.role)
        flash(f"Akun {user.name} aktif lagi.", "success")
    else:
        db.session.rollback()
        flash(f"Akun {user.name} sudah aktif.", "info")
    return _back()


@admin_bp.route("/user/<int:user_id>/buka-kunci", methods=["POST"])
def user_unlock(user_id):
    _check_form()
    user = _user(user_id, lock=True)
    if user.locked_until is None and user.failed_login_count == 0:
        db.session.rollback()
        flash(f"Akun {user.name} tidak terkunci.", "info")
        return _back()
    user.locked_until = None
    user.failed_login_count = 0
    db.session.commit()
    catat("user_unlocked", user=g.user, target_user_id=user.id, target_role=user.role)
    flash(f"Kunci login {user.name} dibuka.", "success")
    return _back()


@admin_bp.route("/user/<int:user_id>/hapus", methods=["GET", "POST"])
def user_delete(user_id):
    """Figma 4.07: GET = halaman konfirmasi, POST = hapus (anonimisasi)."""
    user = _user(user_id, lock=request.method == "POST")
    form = UserActionForm()
    if request.method == "GET":
        orders = db.session.scalar(db.select(db.func.count(Order.id)).filter_by(user_id=user.id)) or 0
        return render_template("admin/user_delete.html", target=user, orders=orders, form=form,
                               is_self=user.id == g.user.id)

    if not form.validate_on_submit():
        abort(400)
    if not _not_self(user, "delete"):
        return redirect(url_for("admin.user_list"))
    _not_admin_target(user, "delete")

    role = user.role
    user.email = f"deleted-{user.id}{DELETED_DOMAIN}"
    user.name = DELETED_NAME
    user.phone = None
    user.address = None
    user.set_password(secrets.token_urlsafe(32))  # tidak diketahui siapa pun
    user.is_active = False
    user.failed_login_count = 0
    user.locked_until = None
    cart_ids = db.select(Cart.id).where(Cart.user_id == user.id).scalar_subquery()
    db.session.execute(db.delete(CartItem).where(CartItem.cart_id.in_(cart_ids)))
    db.session.execute(db.delete(Cart).where(Cart.user_id == user.id))
    db.session.execute(db.delete(Address).where(Address.user_id == user.id))
    db.session.execute(db.delete(WishlistItem).where(WishlistItem.user_id == user.id))
    db.session.commit()
    catat("user_deleted", user=g.user, target_user_id=user.id, target_role=role)
    flash("Akun dihapus. Riwayat pesanan tetap disimpan untuk laporan transaksi.", "success")
    return redirect(url_for("admin.user_list"))
