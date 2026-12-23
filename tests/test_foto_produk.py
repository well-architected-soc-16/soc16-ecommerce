"""Upload dan penyajian foto produk: validasi Pillow, simpan di luar static/, hak akses produk tersembunyi."""
import io
import os

from PIL import Image

from extensions import db
from models import Brand, Product
from tests.test_checkout import _client, _jpeg, shop  # noqa: F401


def _product_payload(brand_id, **extra):
    data = {
        "name": "Sepatu Foto Uji",
        "brand_id": str(brand_id),
        "color_keys": ["black"],
        "audience": "unisex",
        "product_type": "sneakers",
        "price": "500000",
        "sizes": "40:5",
        "is_active": "y",
    }
    data.update(extra)
    return data


def _png(size=(1600, 800)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


def test_upload_tampil_ganti_hapus_foto_produk(shop, tmp_path):  # noqa: F811
    app, ids, _ = shop
    app.config["PRODUCT_UPLOAD_DIR"] = str(tmp_path / "foto-produk")
    admin = _client(app, ids["admin"])
    with app.app_context():
        brand_id = db.session.execute(db.select(Brand.id)).scalar_one()

    # Tambah produk dengan foto JPG
    res = admin.post(
        "/admin/produk/baru",
        data=_product_payload(brand_id, image=(io.BytesIO(_jpeg()), "sepatu.jpg")),
        content_type="multipart/form-data",
    )
    assert res.status_code == 302
    with app.app_context():
        product = db.session.execute(db.select(Product).filter_by(name="Sepatu Foto Uji")).scalar_one()
        first_name, product_id, slug = product.image_filename, product.id, product.slug
    assert first_name and first_name.endswith(".jpg")
    first_path = os.path.join(app.config["PRODUCT_UPLOAD_DIR"], first_name)
    assert os.path.isfile(first_path)

    # Disajikan publik saat produk aktif & tampil di kartu + detail
    guest = _client(app)
    img_res = guest.get(f"/produk/foto/{first_name}")
    assert img_res.status_code == 200 and img_res.mimetype == "image/jpeg"
    assert f"/produk/foto/{first_name}" in guest.get("/produk").get_data(as_text=True)
    assert f"/produk/foto/{first_name}" in guest.get(f"/produk/{slug}").get_data(as_text=True)

    # Ganti foto dengan PNG besar (diperkecil maks 1200 px) dan file lama terhapus
    res = admin.post(
        f"/admin/produk/{product_id}/edit",
        data=_product_payload(brand_id, image=(io.BytesIO(_png()), "baru.png")),
        content_type="multipart/form-data",
    )
    assert res.status_code == 302
    with app.app_context():
        second_name = db.session.get(Product, product_id).image_filename
    assert second_name != first_name and second_name.endswith(".png")
    assert not os.path.exists(first_path)
    second_path = os.path.join(app.config["PRODUCT_UPLOAD_DIR"], second_name)
    with Image.open(second_path) as im:
        assert max(im.size) <= 1200

    # Hapus foto lewat checkbox remove_image
    res = admin.post(
        f"/admin/produk/{product_id}/edit",
        data=_product_payload(brand_id, remove_image="y"),
        content_type="multipart/form-data",
    )
    assert res.status_code == 302
    with app.app_context():
        assert db.session.get(Product, product_id).image_filename is None
    assert not os.path.exists(second_path)


def test_tolak_file_bukan_gambar_dan_traversal(shop, tmp_path):  # noqa: F811
    app, ids, _ = shop
    app.config["PRODUCT_UPLOAD_DIR"] = str(tmp_path / "foto-produk")
    admin = _client(app, ids["admin"])
    with app.app_context():
        brand_id = db.session.execute(db.select(Brand.id)).scalar_one()

    res = admin.post(
        "/admin/produk/baru",
        data=_product_payload(brand_id, image=(io.BytesIO(b"bukan gambar"), "jahat.jpg")),
        content_type="multipart/form-data",
    )
    assert res.status_code == 200
    assert "Foto bukan gambar JPG/PNG yang valid." in res.get_data(as_text=True)

    # Path traversal ditolak 404
    assert _client(app).get("/produk/foto/..%2Fconfig.py").status_code == 404
    assert _client(app).get("/produk/foto/tidak-valid.jpg").status_code == 404


def test_foto_produk_tersembunyi_hanya_admin(shop, tmp_path):  # noqa: F811
    app, ids, _ = shop
    app.config["PRODUCT_UPLOAD_DIR"] = str(tmp_path / "foto-produk")
    admin = _client(app, ids["admin"])
    with app.app_context():
        brand_id = db.session.execute(db.select(Brand.id)).scalar_one()

    payload = _product_payload(brand_id, image=(io.BytesIO(_jpeg()), "rahasia.jpg"))
    payload.pop("is_active")  # disembunyikan
    admin.post("/admin/produk/baru", data=payload, content_type="multipart/form-data")
    with app.app_context():
        fname = db.session.execute(db.select(Product.image_filename).filter_by(name="Sepatu Foto Uji")).scalar_one()

    assert _client(app).get(f"/produk/foto/{fname}").status_code == 404
    assert _client(app, ids["budi"]).get(f"/produk/foto/{fname}").status_code == 404
    assert admin.get(f"/produk/foto/{fname}").status_code == 200
