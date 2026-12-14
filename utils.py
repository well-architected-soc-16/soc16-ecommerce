import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from flask import current_app, redirect, request, url_for
from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import RequestRedirect

from extensions import db


def buat_slug(teks):
    teks = unicodedata.normalize("NFKD", teks).encode("ascii", "ignore").decode()
    teks = re.sub(r"[^a-zA-Z0-9]+", "-", teks).strip("-").lower()
    return teks or "item"


def slug_unik(model, teks, abaikan_id=None):
    dasar = buat_slug(teks)[:100]
    slug = dasar
    nomor = 2
    while True:
        pemilik = db.session.execute(
            db.select(model.id).filter_by(slug=slug)
        ).scalar_one_or_none()
        if pemilik is None or pemilik == abaikan_id:
            return slug
        slug = f"{dasar}-{nomor}"
        nomor += 1


def safe_next(target):
    """Kembalikan target hanya kalau berupa path lokal ("/produk/x?a=1"); selain itu None.

    Mencegah open redirect: menolak URL absolut ("https://evil.com"), protocol-relative
    ("//evil.com"), backslash ("/\\evil.com" dibaca browser sebagai "//evil.com"), dan karakter kontrol.
    """
    if not target or not isinstance(target, str) or len(target) > 500:
        return None
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return None
    return target


def local_url(target):
    """URL internal yang aman untuk parameter next, atau None.

    Lapis 1: safe_next() -> hanya path lokal.
    Lapis 2 (whitelist): path harus cocok dengan route GET aplikasi ini; URL lalu DIBANGUN ULANG
    dengan url_for(), jadi yang dipakai redirect selalu URL buatan server, bukan teks dari user.
    Route yang tidak ada / bukan GET (mis. /keranjang/1/hapus) -> None.
    """
    path = safe_next(target)
    if path is None:
        return None
    parts = urlsplit(path)
    adapter = current_app.url_map.bind_to_environ(request.environ)
    try:
        endpoint, view_args = adapter.match(parts.path, method="GET")
    except (NotFound, MethodNotAllowed, RequestRedirect):
        return None
    if endpoint == "static":  # next selalu halaman, bukan file statis
        return None
    query = {
        key: values
        for key, values in parse_qs(parts.query, keep_blank_values=True).items()
        if key not in view_args and key != "_external"
    }
    return url_for(endpoint, **view_args, **query)


def redirect_local(target, fallback):
    """Satu-satunya tempat redirect ke tujuan dari user (next). Tujuan tidak aman -> fallback.

    fallback harus URL buatan server (url_for). Semua route memakai fungsi ini, bukan redirect(next),
    supaya pengecekan open redirect ada di satu tempat (dan CodeQL url-redirection paling banyak
    menunjuk satu baris ini).
    """
    return redirect(local_url(target) or fallback)


def current_path():
    """Path + query halaman sekarang, untuk parameter next (mis. "/produk?brand=nike")."""
    query = request.query_string.decode("utf-8", "ignore")
    return request.path + (f"?{query}" if query else "")


def url_with(**changes):
    """URL halaman sekarang dengan parameter query diubah; nilai None menghapus parameter.

    Parameter yang muncul berkali-kali (mis. ?brand=nike&brand=puma) tetap terbawa semua.
    Dipakai tautan urut/filter supaya parameter lain tetap terbawa. Nilai tetap divalidasi
    whitelist di route masing-masing.
    """
    view_args = request.view_args or {}
    args = {k: v for k, v in request.args.to_dict(flat=False).items() if k not in view_args and k != "_external"}
    for key, value in changes.items():
        if value is None:
            args.pop(key, None)
        else:
            args[key] = value
    return url_for(request.endpoint, **view_args, **args)
