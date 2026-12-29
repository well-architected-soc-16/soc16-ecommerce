"""Buku alamat customer (#64): /akun/alamat.

Aturan: hanya customer (tamu -> Masuk; admin GET -> dashboard, admin POST -> 403 + access_denied).
Setiap alamat dicari dengan id DAN user_id pemilik -> alamat orang lain = 404 (tidak ada IDOR).
Aksi yang mengubah data hanya POST + CSRF. Maks MAX_ADDRESSES per user.
Satu alamat utama per user: alamat utama lama dilepas dulu (UNIQUE parsial di DB jadi pengaman terakhir).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from audit import catat
from extensions import db
from forms.address import AddressActionForm, AddressForm
from models import Address, MAX_ADDRESSES, User

address_bp = Blueprint("address", __name__, url_prefix="/akun/alamat")


def _require_customer():
    if g.user is None:
        flash("Masuk dulu untuk mengelola alamat.", "error")
        return redirect(url_for("auth.login", next=request.path if request.method == "GET" else url_for("address.index")))
    if g.user.is_admin:
        if request.method == "GET":
            flash("Akun admin tidak memakai buku alamat.", "info")
            return redirect(url_for("admin.dashboard"))
        catat("access_denied", user=g.user, path=request.path)
        abort(403)
    return None


@address_bp.before_request
def guard():
    return _require_customer()


def user_addresses(user_id):
    """Alamat milik user, utama dulu lalu terbaru. Dipakai juga oleh checkout."""
    return db.session.execute(
        db.select(Address).filter_by(user_id=user_id)
        .order_by(Address.is_default.desc(), Address.created_at.desc(), Address.id.desc())
    ).scalars().all()


def _own(address_id):
    address = db.session.execute(
        db.select(Address).filter_by(id=address_id, user_id=g.user.id)
    ).scalar_one_or_none()
    if address is None:
        abort(404)
    return address


def _count():
    return db.session.scalar(db.select(db.func.count(Address.id)).filter_by(user_id=g.user.id)) or 0


def _lock_user(user_id):
    """Kunci baris user (FOR UPDATE) supaya aksi alamat milik user yang sama berjalan bergantian:
    dua klik "Jadikan utama" / tambah alamat bersamaan tidak bentrok di UNIQUE atau melewati batas."""
    db.session.execute(db.select(User.id).filter_by(id=user_id).with_for_update())


def set_default(address):
    """Lepas alamat utama lama milik user yang sama, lalu tandai yang ini. Belum commit."""
    _lock_user(address.user_id)
    db.session.execute(
        db.update(Address).where(Address.user_id == address.user_id, Address.is_default.is_(True), Address.id != address.id)
        .values(is_default=False)
    )
    db.session.flush()
    address.is_default = True


def save_new_address(user_id, label, name, phone, text, make_default=False):
    """Tambah alamat (dipakai form & checkout). None kalau sudah MAX_ADDRESSES. Belum commit."""
    _lock_user(user_id)
    count = db.session.scalar(db.select(db.func.count(Address.id)).filter_by(user_id=user_id)) or 0
    if count >= MAX_ADDRESSES:
        return None
    address = Address(user_id=user_id, label=label, recipient_name=name, recipient_phone=phone, address=text)
    db.session.add(address)
    db.session.flush()
    if make_default or count == 0:  # alamat pertama otomatis utama
        set_default(address)
    return address


def _fill(address, form):
    address.label = form.label.data.strip()
    address.recipient_name = form.recipient_name.data.strip()
    address.recipient_phone = form.recipient_phone.data.strip()
    address.address = form.address.data.strip()


@address_bp.route("/")
def index():
    return render_template(
        "shop/addresses.html", addresses=user_addresses(g.user.id), action_form=AddressActionForm(),
        max_addresses=MAX_ADDRESSES,
    )


@address_bp.route("/tambah", methods=["GET", "POST"])
def create():
    if _count() >= MAX_ADDRESSES:
        flash(f"Maksimal {MAX_ADDRESSES} alamat. Hapus salah satu dulu.", "error")
        return redirect(url_for("address.index"))
    form = AddressForm()
    if form.validate_on_submit():
        address = save_new_address(g.user.id, form.label.data.strip(), form.recipient_name.data.strip(),
                                   form.recipient_phone.data.strip(), form.address.data.strip(), form.is_default.data)
        if address is None:
            db.session.rollback()
            flash(f"Maksimal {MAX_ADDRESSES} alamat. Hapus salah satu dulu.", "error")
            return redirect(url_for("address.index"))
        db.session.commit()
        flash(f"Alamat \"{address.label}\" disimpan.", "success")
        return redirect(url_for("address.index"))
    return render_template("shop/address_form.html", form=form, address=None)


@address_bp.route("/<int:address_id>/ubah", methods=["GET", "POST"])
def edit(address_id):
    address = _own(address_id)
    form = AddressForm(obj=address)
    if request.method == "GET":
        form.is_default.data = address.is_default
    if form.validate_on_submit():
        _fill(address, form)
        if form.is_default.data and not address.is_default:
            set_default(address)
        db.session.commit()
        flash(f"Alamat \"{address.label}\" diperbarui.", "success")
        return redirect(url_for("address.index"))
    return render_template("shop/address_form.html", form=form, address=address)


@address_bp.route("/<int:address_id>/utama", methods=["POST"])
def make_default(address_id):
    if not AddressActionForm().validate_on_submit():
        abort(400)
    address = _own(address_id)
    set_default(address)
    db.session.commit()
    flash(f"\"{address.label}\" jadi alamat utama.", "success")
    return redirect(url_for("address.index"))


@address_bp.route("/<int:address_id>/hapus", methods=["POST"])
def delete(address_id):
    if not AddressActionForm().validate_on_submit():
        abort(400)
    address = _own(address_id)
    was_default, label = address.is_default, address.label
    db.session.delete(address)
    db.session.flush()
    if was_default:  # alamat utama dihapus -> alamat terbaru yang tersisa jadi utama
        rest = user_addresses(g.user.id)
        if rest:
            set_default(rest[0])
    db.session.commit()
    flash(f"Alamat \"{label}\" dihapus. Pesanan lama tidak berubah.", "success")
    return redirect(url_for("address.index"))
