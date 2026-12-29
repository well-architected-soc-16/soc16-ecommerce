"""Halaman hasil POST yang gagal validasi memuat skrip pengganti riwayat (Back tidak mengirim ulang form)."""
from tests.test_checkout import ADDRESS, _client, shop  # noqa: F401

SCRIPT = "js/tanpa-kirim-ulang.js"


def test_post_gagal_memuat_skrip_get_tidak(shop):  # noqa: F811
    app, ids, size_id = shop
    budi = _client(app, ids["budi"])
    budi.post("/keranjang/tambah", data={"product_size_id": size_id, "quantity": 1, "next": "/produk"})

    assert SCRIPT not in budi.get("/checkout").get_data(as_text=True)
    failed = budi.post("/checkout", data={**ADDRESS, "recipient_phone": "abc"})
    assert failed.status_code == 200 and SCRIPT in failed.get_data(as_text=True)
    # sukses tetap redirect (PRG), bukan halaman hasil POST
    assert "/bayar" in budi.post("/checkout", data=ADDRESS).headers["Location"]
