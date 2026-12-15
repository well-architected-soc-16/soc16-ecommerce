"""Ulasan #70 (FR-005): hanya pembeli Selesai, 1 per produk, ubah/hapus milik sendiri, foto aman."""
import io
import os

from PIL import Image

from extensions import db
from models import AuditLog, Order, Product, Review, ReviewPhoto
from tests.test_checkout import _client, _get, _jpeg, _order, shop  # noqa: F401

SLUG = "/produk/sepatu-uji"


def _completed(app, client, size_id):
    number = _order(app, client, size_id, qty=1)
    with app.app_context():
        order = db.session.execute(db.select(Order).filter_by(order_number=number)).scalar_one()
        order.status = "completed"
        db.session.commit()
    return number


def _post(client, **data):
    payload = {"rating": "5", "comment": "Nyaman, ukuran pas."}
    payload.update(data)
    return client.post(f"{SLUG}/ulasan", data=payload, content_type="multipart/form-data")


def _reviews(app):
    with app.app_context():
        return db.session.execute(db.select(Review)).scalars().all()


def _png(size=(2400, 1200)):
    buf = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(buf, "PNG")
    return buf.getvalue()


def test_hanya_pembeli_selesai(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    assert "Masuk untuk menulis ulasan" in _client(app).get(SLUG).get_data(as_text=True)
    assert "/login" in _post(_client(app)).headers["Location"]
    assert _post(_client(app, ids["admin"])).status_code == 403

    _order(app, budi, size_id, qty=1)  # belum Selesai
    _post(budi)
    assert _reviews(app) == []
    assert "Hanya pembeli" in budi.get(SLUG).get_data(as_text=True)


def test_tulis_satu_kali_snapshot(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    number = _completed(app, budi, size_id)
    assert "Kirim ulasan" in budi.get(SLUG).get_data(as_text=True)

    _post(budi, comment="<script>alert(1)</script> mantap")
    (review,) = _reviews(app)
    order = _get(app, Order, order_number=number)
    assert review.rating == 5 and review.order_id == order.id and review.size == "42"
    html = _client(app).get(SLUG).get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html and "Pembeli terverifikasi" in html

    _post(budi, rating="1")  # kedua kalinya ditolak
    assert len(_reviews(app)) == 1 and _reviews(app)[0].rating == 5
    with app.app_context():
        assert db.session.execute(db.select(AuditLog).filter_by(event="review_created")).first()


def test_input_tidak_valid(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    _completed(app, budi, size_id)
    for bad in ({"rating": "6"}, {"rating": "0"}, {"rating": "abc"}, {"rating": ""}, {"comment": "x" * 1001}):
        _post(budi, **bad)
    assert _reviews(app) == []


def test_ubah_hapus_milik_sendiri(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    _completed(app, budi, size_id)
    _post(budi, photos=(io.BytesIO(_jpeg()), "a.jpg"))
    review = _reviews(app)[0]

    assert sari.get(f"/ulasan/{review.id}/ubah").status_code == 404
    assert sari.post(f"/ulasan/{review.id}/ubah", data={"rating": "1"}).status_code == 404
    assert sari.post(f"/ulasan/{review.id}/hapus").status_code == 404
    assert _get(app, Review, id=review.id).rating == 5

    assert "Simpan perubahan" in budi.get(f"/ulasan/{review.id}/ubah").get_data(as_text=True)
    with app.app_context():
        photo = db.session.execute(db.select(ReviewPhoto)).scalar_one()
        photo_id, name = photo.id, photo.filename
    path = os.path.join(app.config["REVIEW_UPLOAD_DIR"], name)
    assert os.path.isfile(path)
    budi.post(f"/ulasan/{review.id}/ubah", data={"rating": "3", "comment": "Diubah", "hapus_foto": str(photo_id)},
              content_type="multipart/form-data")
    updated = _get(app, Review, id=review.id)
    assert updated.rating == 3 and updated.comment == "Diubah" and not os.path.exists(path)

    budi.post(f"/ulasan/{review.id}/hapus")
    assert _reviews(app) == []


def test_foto_aman(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    _completed(app, budi, size_id)
    files = [(io.BytesIO(_jpeg(exif=True)), "a.jpg"), (io.BytesIO(_png()), "b.png"),
             (io.BytesIO(b"<?php system($_GET[1]); ?>"), "shell.jpg"),
             (io.BytesIO(_jpeg()), "c.jpg"), (io.BytesIO(_jpeg()), "d.jpg")]
    page = _post(budi, photos=files)
    (review,) = _reviews(app)
    with app.app_context():
        photos = db.session.execute(db.select(ReviewPhoto).order_by(ReviewPhoto.id)).scalars().all()
        names = [p.filename for p in photos]
    assert len(names) == 3  # shell ditolak, foto ke-5 melewati batas 3
    assert page.status_code == 302

    jpg = os.path.join(app.config["REVIEW_UPLOAD_DIR"], names[0])
    with Image.open(jpg) as img:
        assert not img.getexif()  # EXIF dibuang
    with Image.open(os.path.join(app.config["REVIEW_UPLOAD_DIR"], names[1])) as img:
        assert max(img.size) == 1600  # diperkecil

    anon = _client(app)
    response = anon.get(f"/ulasan/foto/{names[0]}")
    assert response.status_code == 200 and response.mimetype == "image/jpeg"
    for bad in ("../../app.py", "..%2F..%2Fapp.py", "0" * 32 + ".jpg", "abc.php"):
        assert anon.get(f"/ulasan/foto/{bad}").status_code == 404

    with app.app_context():  # produk disembunyikan -> foto tidak disajikan
        db.session.execute(db.update(Product).values(is_active=False))
        db.session.commit()
    assert anon.get(f"/ulasan/foto/{names[0]}").status_code == 404
