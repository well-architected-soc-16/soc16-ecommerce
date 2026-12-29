"""Buku alamat #64: CRUD milik sendiri, IDOR 404, maks 5, dipakai di checkout (snapshot)."""
from extensions import db
from models import Address, MAX_ADDRESSES, Order
from tests.test_checkout import ADDRESS, _client, _get, shop  # noqa: F401

NEW = {"label": "Rumah", "recipient_name": "Budi Santoso", "recipient_phone": "0812-1111-2222",
       "address": "Jl. Engku Putri No. 1, Batam Centre"}


def _add(client, **kw):
    return client.post("/akun/alamat/tambah", data={**NEW, **kw})


def _addresses(app, user_id):
    with app.app_context():
        return db.session.execute(db.select(Address).filter_by(user_id=user_id).order_by(Address.id)).scalars().all()


def _checkout(app, client, size_id, data):
    client.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    return client.post("/checkout", data={**ADDRESS, **data})


def test_tamu_dan_admin(shop):  # noqa: F811
    app, ids, _ = shop
    assert "/login" in _client(app).get("/akun/alamat/").headers["Location"]
    admin = _client(app, ids["admin"])
    assert admin.get("/akun/alamat/").headers["Location"].endswith("/admin/")
    assert admin.post("/akun/alamat/tambah", data=NEW).status_code == 403


def test_tambah_utama_ubah_hapus(shop):  # noqa: F811
    app, ids, _ = shop
    budi = _client(app, ids["budi"])
    _add(budi)
    _add(budi, label="Kantor", address="Kawasan Industri Batamindo, Muka Kuning")
    home, office = _addresses(app, ids["budi"])
    assert home.is_default and not office.is_default  # alamat pertama otomatis utama

    budi.post(f"/akun/alamat/{office.id}/utama")
    home, office = _addresses(app, ids["budi"])
    assert office.is_default and not home.is_default

    budi.post(f"/akun/alamat/{home.id}/ubah", data={**NEW, "label": "Kos", "recipient_phone": "0813-0000-0000"})
    assert _get(app, Address, id=home.id).label == "Kos"
    # data tidak valid ditolak
    page = budi.post(f"/akun/alamat/{home.id}/ubah", data={**NEW, "recipient_phone": "abc", "address": "pendek"})
    assert page.status_code == 200 and _get(app, Address, id=home.id).recipient_phone == "0813-0000-0000"

    budi.post(f"/akun/alamat/{office.id}/hapus")  # hapus alamat utama -> sisa jadi utama
    rest = _addresses(app, ids["budi"])
    assert [a.id for a in rest] == [home.id] and rest[0].is_default


def test_alamat_orang_lain_404(shop):  # noqa: F811
    app, ids, _ = shop
    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    _add(budi)
    target = _addresses(app, ids["budi"])[0]
    assert target.recipient_name not in sari.get("/akun/alamat/").get_data(as_text=True)
    assert sari.get(f"/akun/alamat/{target.id}/ubah").status_code == 404
    assert sari.post(f"/akun/alamat/{target.id}/ubah", data={**NEW, "label": "Dicuri"}).status_code == 404
    assert sari.post(f"/akun/alamat/{target.id}/utama").status_code == 404
    assert sari.post(f"/akun/alamat/{target.id}/hapus").status_code == 404
    still = _get(app, Address, id=target.id)
    assert still.label == "Rumah" and still.is_default


def test_maksimal_dan_escape(shop):  # noqa: F811
    app, ids, _ = shop
    budi = _client(app, ids["budi"])
    _add(budi, label="<script>alert(1)</script>")
    for i in range(MAX_ADDRESSES + 2):
        _add(budi, label=f"A{i}")
    assert len(_addresses(app, ids["budi"])) == MAX_ADDRESSES
    html = budi.get("/akun/alamat/").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "Tambah alamat" not in html


def test_checkout_pakai_alamat_tersimpan_snapshot(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    _add(budi)
    saved = _addresses(app, ids["budi"])[0]
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})
    page = budi.get("/checkout").get_data(as_text=True)
    assert f'value="{saved.id}" class="mt-1 w-4 h-4 accent-ink" checked' in page  # alamat utama terpilih

    # isian manual diabaikan; data penerima dari alamat tersimpan
    response = budi.post("/checkout", data={**ADDRESS, "address_id": str(saved.id), "recipient_name": "Palsu"})
    number = response.headers["Location"].split("/")[2]
    order = _get(app, Order, order_number=number)
    assert (order.recipient_name, order.recipient_phone, order.shipping_address) == (
        NEW["recipient_name"], NEW["recipient_phone"], NEW["address"])

    budi.post(f"/akun/alamat/{saved.id}/ubah", data={**NEW, "address": "Alamat lain yang sudah diubah"})
    budi.post(f"/akun/alamat/{saved.id}/hapus")
    assert _get(app, Order, order_number=number).shipping_address == NEW["address"]  # pesanan lama tetap


def test_checkout_alamat_orang_lain_ditolak(shop):  # noqa: F811
    app, ids, size_id = shop
    budi, sari = _client(app, ids["budi"]), _client(app, ids["sari"])
    _add(budi)
    target = _addresses(app, ids["budi"])[0]
    for bad in (str(target.id), "-1", "abc", "1 OR 1=1", "99999"):
        page = _checkout(app, sari, size_id, {"address_id": bad})
        assert page.status_code == 200 and "Alamat tidak ditemukan" in page.get_data(as_text=True)
        assert NEW["address"] not in page.get_data(as_text=True)
    with app.app_context():
        assert db.session.scalar(db.select(db.func.count(Order.id))) == 0


def test_checkout_alamat_baru_disimpan(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    response = _checkout(app, budi, size_id, {"address_id": "new", "save_address": "y", "address_label": "Kantor"})
    assert "/bayar" in response.headers["Location"]
    saved = _addresses(app, ids["budi"])
    assert len(saved) == 1 and saved[0].label == "Kantor" and saved[0].is_default
    assert saved[0].address == ADDRESS["shipping_address"]

    # tanpa centang: tidak disimpan
    _checkout(app, budi, size_id, {"address_id": "new"})
    assert len(_addresses(app, ids["budi"])) == 1
