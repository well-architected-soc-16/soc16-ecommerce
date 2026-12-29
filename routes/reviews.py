"""Tulis / ubah / hapus ulasan + penyaji foto ulasan (#70, FR-005, Figma 3.01).

Aturan:
- Hanya customer yang punya pesanan **completed** berisi produk itu (dicek di server, bukan dari form);
  order_id + ukuran yang dibeli disalin ke ulasan (snapshot). Satu ulasan per user per produk (UNIQUE).
- Ubah/hapus hanya milik sendiri: dicari dengan id DAN user_id -> ulasan orang lain 404 (IDOR).
- Aksi hanya POST + CSRF. Tamu -> Masuk; admin -> 403 + access_denied (ulasan hanya dari pembeli).
- Foto: maks 3, isi file dicek Pillow & disimpan ulang tanpa EXIF (review_photos.py), nama acak di luar
  web root. Foto hanya disajikan kalau ulasannya ada dan produknya aktif.
"""
import os

from flask import abort, flash, g, redirect, render_template, request, send_file, url_for
from sqlalchemy.exc import IntegrityError

from audit import catat
from extensions import db
from forms.review import ReviewDeleteForm, ReviewForm
from models import Order, OrderItem, Product, ProductSize, Review, ReviewPhoto
from payments import ProofError
from review_photos import MAX_PHOTOS, MIME, delete_photo, photo_path, save_photo
from routes.shop import shop_bp


def purchase_of(user_id, product_id):
    """(order_id, ukuran) dari pesanan Selesai terbaru user yang berisi produk ini, atau None."""
    return db.session.execute(
        db.select(Order.id, OrderItem.size)
        .join(OrderItem, OrderItem.order_id == Order.id)
        .join(ProductSize, ProductSize.id == OrderItem.product_size_id)
        .where(Order.user_id == user_id, Order.status == "completed", ProductSize.product_id == product_id)
        .order_by(Order.completed_at.desc(), Order.id.desc())
        .limit(1)
    ).first()


def _require_customer(back_to):
    if g.user is None:
        flash("Masuk dulu untuk menulis ulasan.", "error")
        return redirect(url_for("auth.login", next=back_to))
    if g.user.is_admin:
        catat("access_denied", user=g.user, path=request.path)
        abort(403)
    return None


def _product(slug):
    return db.first_or_404(db.select(Product).filter_by(slug=slug, is_active=True))


def _own_review(review_id):
    review = db.session.execute(
        db.select(Review).filter_by(id=review_id, user_id=g.user.id)
    ).scalar_one_or_none()
    if review is None or not review.product.is_active:
        abort(404)
    return review


def _save_photos(review, files):
    """Simpan foto baru (sisa kuota MAX_PHOTOS). Mengembalikan daftar pesan error; file yang ditolak dilewati."""
    files = [f for f in files if f and f.filename]
    room = MAX_PHOTOS - len(review.photos)
    errors, skipped = [], 0
    for f in files:
        if room <= 0:  # file yang ditolak tidak memakan jatah; sisanya di atas batas dilewati
            skipped += 1
            continue
        try:
            review.photos.append(ReviewPhoto(filename=save_photo(f)))
            room -= 1
        except ProofError as e:
            errors.append(f"{e} ({f.filename[:60]})")
    if skipped:
        errors.append(f"Maksimal {MAX_PHOTOS} foto per ulasan; {skipped} foto tidak disimpan.")
    return errors


def _flash_form_errors(form):
    for errors in form.errors.values():
        for err in errors:
            flash(err, "error")


@shop_bp.route("/produk/<slug>/ulasan", methods=["POST"])
def review_create(slug):
    back = url_for("shop.detail", slug=slug) + "#ulasan"
    denied = _require_customer(back)
    if denied:
        return denied
    product = _product(slug)
    form = ReviewForm()
    if not form.validate_on_submit():
        _flash_form_errors(form)
        return redirect(back)

    bought = purchase_of(g.user.id, product.id)
    if bought is None:
        flash("Hanya pembeli dengan pesanan berstatus Selesai yang bisa memberi ulasan.", "error")
        return redirect(back)
    if db.session.execute(db.select(Review.id).filter_by(user_id=g.user.id, product_id=product.id)).first():
        flash("Kamu sudah memberi ulasan untuk produk ini. Ubah ulasanmu kalau ingin memperbaruinya.", "error")
        return redirect(back)

    review = Review(product_id=product.id, user_id=g.user.id, order_id=bought.id, size=bought.size,
                    rating=form.rating.data, comment=(form.comment.data or "").strip() or None)
    db.session.add(review)
    try:
        db.session.flush()  # UNIQUE (user, produk) dicek di sini -> kirim ganda bersamaan ditolak
    except IntegrityError:
        db.session.rollback()
        flash("Kamu sudah memberi ulasan untuk produk ini.", "error")
        return redirect(back)
    photo_errors = _save_photos(review, request.files.getlist(form.photos.name))
    db.session.commit()
    catat("review_created", user=g.user, product_id=product.id, review_id=review.id, rating=review.rating,
          photos=len(review.photos))
    for err in photo_errors:
        flash(err, "error")
    flash("Terima kasih! Ulasanmu sudah tampil.", "success")
    return redirect(back)


@shop_bp.route("/ulasan/<int:review_id>/ubah", methods=["GET", "POST"])
def review_edit(review_id):
    denied = _require_customer(url_for("shop.review_edit", review_id=review_id))
    if denied:
        return denied
    review = _own_review(review_id)
    form = ReviewForm()
    if request.method == "GET":
        form.rating.data, form.comment.data = review.rating, review.comment
    if form.validate_on_submit():
        review.rating = form.rating.data
        review.comment = (form.comment.data or "").strip() or None
        # Hapus foto yang dicentang: hanya id foto milik ulasan ini (id lain diabaikan)
        remove = {int(v) for v in request.form.getlist("hapus_foto") if v.isdigit()}
        removed_files = []
        for photo in list(review.photos):
            if photo.id in remove:
                removed_files.append(photo.filename)
                review.photos.remove(photo)
        db.session.flush()
        photo_errors = _save_photos(review, request.files.getlist(form.photos.name))
        db.session.commit()
        for name in removed_files:
            delete_photo(name)
        catat("review_updated", user=g.user, product_id=review.product_id, review_id=review.id,
              rating=review.rating, photos=len(review.photos))
        for err in photo_errors:
            flash(err, "error")
        flash("Ulasan diperbarui.", "success")
        return redirect(url_for("shop.detail", slug=review.product.slug) + "#ulasan")
    return render_template("shop/review_edit.html", review=review, form=form, delete_form=ReviewDeleteForm(),
                           max_photos=MAX_PHOTOS)


@shop_bp.route("/ulasan/<int:review_id>/hapus", methods=["POST"])
def review_delete(review_id):
    denied = _require_customer(url_for("shop.review_edit", review_id=review_id))
    if denied:
        return denied
    if not ReviewDeleteForm().validate_on_submit():
        abort(400)
    review = _own_review(review_id)
    slug, files, product_id = review.product.slug, [p.filename for p in review.photos], review.product_id
    db.session.delete(review)
    db.session.commit()
    for name in files:
        delete_photo(name)
    catat("review_deleted", user=g.user, product_id=product_id, review_id=review_id)
    flash("Ulasan dihapus.", "success")
    return redirect(url_for("shop.detail", slug=slug) + "#ulasan")


@shop_bp.route("/ulasan/foto/<filename>")
def review_photo(filename):
    """Foto ulasan publik, tapi hanya file yang tercatat di review_photos & produknya aktif."""
    path = photo_path(filename)
    if path is None:
        abort(404)
    found = db.session.execute(
        db.select(ReviewPhoto.id)
        .join(Review, Review.id == ReviewPhoto.review_id)
        .join(Product, Product.id == Review.product_id)
        .where(ReviewPhoto.filename == filename, Product.is_active.is_(True))
    ).first()
    if found is None or not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype=MIME[os.path.splitext(filename)[1]], max_age=3600)
