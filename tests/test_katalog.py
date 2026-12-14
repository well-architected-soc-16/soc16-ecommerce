"""Filter katalog /produk (#36): whitelist parameter, gabungan filter, chip, pagination, tanpa N+1."""
import re

import pytest
from sqlalchemy import event

from routes import katalog
from utils import url_with


# ---------- tanpa database ----------

def _parse(app, query):
    with app.test_request_context("/produk?" + query):
        return katalog.parse_filters()


def test_parameter_aneh_diabaikan(app):
    f = _parse(app, "warna=ungu2&warna=black&ukuran=99&ukuran=%27OR1%3D1&ukuran=42.5&harga_min=abc"
                    "&harga_maks=-5&urut=DROP&koleksi=x&stok=semua&jenis=roket&page=-3")
    assert f["colors"] == ["black"]
    assert f["sizes"] == ["42.5"]
    assert f["price_min"] is None and f["price_max"] is None
    assert f["sort"] == "terbaru"
    assert f["collections"] == [] and f["stocks"] == [] and f["types"] == []
    assert f["page"] == 1


def test_duplikat_dan_batas_jumlah(app):
    f = _parse(app, "&".join(["warna=black"] * 5 + [f"ukuran={n}" for n in range(16, 50)]))
    assert f["colors"] == ["black"]
    assert len(f["sizes"]) == katalog.MULTI_LIMIT


def test_harga_ditukar_dan_titik_ribuan(app):
    f = _parse(app, "harga_min=3.000.000&harga_maks=1000000")
    assert (f["price_min"], f["price_max"]) == (1_000_000, 3_000_000)
    f = _parse(app, "harga_maks=99999999999999")
    assert f["price_max"] == katalog.PRICE_MAX


def test_tautan_lama_beranda(app):
    f = _parse(app, "stok=terbatas&urut=terlaris&jenis=running&harga_maks=1000000")
    assert f["collections"] == ["terbatas"] and f["stocks"] == []
    assert f["sort"] == "terlaris" and f["types"] == ["running"] and f["price_max"] == 1_000_000


def test_q_dipotong(app):
    assert len(_parse(app, "q=" + "a" * 500)["q"]) == katalog.Q_MAX


def test_url_with_mempertahankan_nilai_berulang(app):
    with app.test_request_context("/produk?brand=nike&brand=puma&page=3"):
        url = url_with(page=None, urut="termurah")
    assert url.count("brand=") == 2 and "page" not in url and "urut=termurah" in url


def test_label_harga():
    assert katalog.price_label(1_000_000, 1_999_999) == "Rp 1–2 juta"
    assert katalog.price_label(1_500_000, None) == "≥ Rp 1.500.000"


# ---------- dengan database (TEST_DATABASE_URL) ----------

@pytest.fixture()
def db_only(has_db):
    if not has_db:
        pytest.skip("butuh TEST_DATABASE_URL")


def _total(html):
    return int(re.search(r"(\d+) produk", html).group(1))


@pytest.mark.parametrize("query", [
    "", "q=nike", "q=%25", "q=zzz-tidak-ada", "brand=tidak-ada", "urut=terlaris", "urut=termahal",
    "koleksi=terbaru&koleksi=terlaris&koleksi=terbatas", "stok=tersedia", "stok=habis", "page=999",
    "ukuran=%27%20OR%201%3D1--", "harga_min=abc", "brand=nike&warna=black&ukuran=42&harga_min=1&stok=tersedia",
])
def test_halaman_selalu_200(client, db_only, query):
    response = client.get("/produk?" + query)
    assert response.status_code == 200


def test_sql_injection_tidak_mengubah_hasil(client, db_only):
    semua = _total(client.get("/produk").get_data(as_text=True))
    for query in ["ukuran=%27%20OR%201%3D1--", "warna=black%27--", "brand=%27%20OR%20%271%27%3D%271", "urut=price;DROP"]:
        assert _total(client.get("/produk?" + query).get_data(as_text=True)) == semua


def test_persen_di_pencarian_bukan_wildcard(client, db_only):
    html = client.get("/produk?q=%25").get_data(as_text=True)
    assert _total(html) == 0


def test_chip_hapus_satu_nilai(client, db_only):
    html = client.get("/produk?warna=black&warna=white&stok=terbatas").get_data(as_text=True)
    links = dict((label, href.replace("&amp;", "&")) for href, label in
                 re.findall(r'<a href="([^"]+)"[^>]*aria-label="Hapus filter ([^"]+)"', html))
    assert links["Hitam"] == "/produk?warna=white&stok=terbatas"
    assert links["Edisi terbatas"] == "/produk?warna=black&warna=white"


def test_urut_termurah(client, db_only):
    html = client.get("/produk?urut=termurah").get_data(as_text=True)
    prices = [int(p.replace(".", "")) for p in re.findall(r"Rp\s?([\d.]+)</p>", html)]
    assert prices == sorted(prices)


def test_tanpa_n_plus_1(app, client, db_only):
    from extensions import db
    count = {"n": 0}

    def hitung(*_args):
        count["n"] += 1

    with app.app_context():
        event.listen(db.engine, "before_cursor_execute", hitung)
    try:
        client.get("/produk")
        sedikit = count["n"]
        count["n"] = 0
        client.get("/produk?urut=terlaris&koleksi=terlaris&warna=black&ukuran=42")
        banyak = count["n"]
    finally:
        with app.app_context():
            event.remove(db.engine, "before_cursor_execute", hitung)
    # Jumlah query tetap kecil, tidak naik per kartu produk
    assert sedikit <= 12 and banyak <= 12
