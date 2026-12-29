"""Halaman kebijakan + retensi log audit #80."""
from datetime import timedelta

from extensions import db
from models import AuditLog, now_utc
from tests.test_checkout import _client, shop  # noqa: F401


def test_halaman_kebijakan_dan_tautan(shop):  # noqa: F811
    app, ids, _ = shop
    for client in (_client(app), _client(app, ids["budi"])):
        html = client.get("/kebijakan").get_data(as_text=True)
        assert "Kebijakan" in html and 'id="pengembalian"' in html
        assert "5 kali salah password" in html and "15 menit" in html  # angka dari kode, bukan teks tetap
        assert "30 menit tidak aktif" in html and "90 hari" in html
        assert "style=" not in html
    footer = _client(app).get("/").get_data(as_text=True)
    assert 'href="/kebijakan"' in footer and 'href="/kebijakan#pengembalian"' in footer
    assert 'href="/kebijakan"' in _client(app).get("/register").get_data(as_text=True)


def test_whatsapp_hanya_bila_diisi(shop):  # noqa: F811
    app, _, _ = shop
    assert "wa.me" not in _client(app).get("/kebijakan").get_data(as_text=True)
    app.config["WA_TOKO"] = "6281200000000"
    assert "https://wa.me/6281200000000" in _client(app).get("/kebijakan").get_data(as_text=True)


def _logs(app, ages):
    with app.app_context():
        for days in ages:
            db.session.add(AuditLog(event="login_success", created_at=now_utc() - timedelta(days=days), detail={}))
        db.session.commit()


def _count(app, **filters):
    with app.app_context():
        return db.session.scalar(db.select(db.func.count(AuditLog.id)).filter_by(**filters))


def test_hapus_log_lama(shop):  # noqa: F811
    app, _, _ = shop
    _logs(app, [1, 89, 91, 120, 400])
    runner = app.test_cli_runner()

    result = runner.invoke(args=["hapus-log-lama", "--coba"])
    assert result.exit_code == 0 and "3 baris" in result.output
    assert _count(app, event="login_success") == 5

    result = runner.invoke(args=["hapus-log-lama"])
    assert result.exit_code == 0 and "3 baris" in result.output
    assert _count(app, event="login_success") == 2
    assert _count(app, event="audit_log_purged") == 1  # penghapusan sendiri tercatat & tidak ikut terhapus

    result = runner.invoke(args=["hapus-log-lama"])  # dijalankan ulang: tidak ada yang dihapus lagi
    assert "0 baris" in result.output and _count(app, event="audit_log_purged") == 2


def test_hapus_log_minimal_30_hari(shop):  # noqa: F811
    app, _, _ = shop
    _logs(app, [10, 40])
    runner = app.test_cli_runner()
    result = runner.invoke(args=["hapus-log-lama", "--hari", "7"])
    assert result.exit_code != 0  # mencegah salah ketik yang menghapus hampir semua log
    assert _count(app, event="login_success") == 2
    result = runner.invoke(args=["hapus-log-lama", "--hari", "30"])
    assert result.exit_code == 0 and _count(app, event="login_success") == 1
