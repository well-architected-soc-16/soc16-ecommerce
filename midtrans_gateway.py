"""Midtrans Snap Sandbox (issue #54, Modul 10 dosen).

Pembungkus tipis midtransclient supaya aturan keamanan ada di satu tempat:
- Hanya Sandbox. MIDTRANS_IS_PRODUCTION tidak dibaca; produksi (uang sungguhan) di luar cakupan PBL.
- Nominal & item SELALU dari pesanan di database (orders/order_items), tidak pernah dari browser.
- order_id Midtrans = order_number Pururuna (format PRN-XXXXXX dicek sebelum dipakai di URL API).
- Setiap panggilan API diberi batas waktu (midtransclient bawaan tanpa timeout -> request bisa menggantung).
- Pesan error Midtrans (bisa berisi detail akun/respons mentah) hanya masuk log server, tidak ke pengguna.
- Status "lunas" hanya dari jawaban server Midtrans + order_id & nominal dicocokkan (map_status/verify).
"""
import logging
import re
from decimal import Decimal

import requests
from flask import current_app

log = logging.getLogger(__name__)

TIMEOUT = 15            # detik per panggilan API
SNAP_EXPIRY_MINUTES = 60  # transaksi Snap kedaluwarsa -> stok tidak tertahan lama
ORDER_NUMBER = re.compile(r"PRN-[2-9A-Z]{6}")
SNAP_JS = "https://app.sandbox.midtrans.com/snap/snap.js"


class GatewayError(Exception):
    """Midtrans tidak bisa dihubungi / menolak permintaan. Pesan untuk pengguna dibuat di route."""


class _RequestsWithTimeout:
    """Pengganti modul `requests` di midtransclient.HttpClient: sama, tapi selalu ada timeout."""

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", TIMEOUT)
        return requests.request(method, url, **kwargs)


def enabled():
    cfg = current_app.config
    return bool(cfg.get("MIDTRANS_SERVER_KEY") and cfg.get("MIDTRANS_CLIENT_KEY"))


def client_key():
    return current_app.config.get("MIDTRANS_CLIENT_KEY", "")


def _snap():
    import midtransclient  # impor di sini: aplikasi tetap jalan walau fitur Midtrans tidak dipakai

    snap = midtransclient.Snap(
        is_production=False,
        server_key=current_app.config["MIDTRANS_SERVER_KEY"],
        client_key=current_app.config["MIDTRANS_CLIENT_KEY"],
    )
    snap.http_client.http_client = _RequestsWithTimeout()
    return snap


def _rupiah(value):
    return int(Decimal(value).quantize(Decimal("1")))


def build_params(order):
    """Parameter Snap dari data pesanan di DB. Jumlah item_details harus = gross_amount."""
    items = [
        {
            "id": f"ITEM-{item.id}",
            "price": _rupiah(item.unit_price),
            "quantity": item.quantity,
            "name": f"{item.product_name} EU {item.size}"[:50],
        }
        for item in order.items
    ]
    if order.shipping_cost:
        items.append({"id": "ONGKIR", "price": _rupiah(order.shipping_cost), "quantity": 1, "name": "Ongkos kirim"})
    return {
        "transaction_details": {"order_id": order.order_number, "gross_amount": _rupiah(order.total_amount)},
        "item_details": items,
        "customer_details": {
            "first_name": order.recipient_name[:50],
            "email": order.user.email,
            "phone": order.recipient_phone,
        },
        "expiry": {"unit": "minute", "duration": SNAP_EXPIRY_MINUTES},
        "credit_card": {"secure": True},
    }


def create_token(order):
    """Snap token untuk pesanan ini. GatewayError kalau gagal."""
    if not ORDER_NUMBER.fullmatch(order.order_number or ""):
        raise GatewayError("order_number tidak valid")
    try:
        result = _snap().create_transaction(build_params(order))
    except Exception as exc:  # MidtransAPIError, timeout, koneksi, JSON rusak
        log.warning("Midtrans create_transaction gagal order=%s: %s", order.order_number, exc)
        raise GatewayError("create_failed") from None
    token = result.get("token")
    if not token:
        raise GatewayError("token kosong")
    return token


def get_status(order_number):
    """Jawaban /v2/<order_id>/status sebagai dict, atau None kalau transaksi belum ada di Midtrans."""
    if not ORDER_NUMBER.fullmatch(order_number or ""):
        raise GatewayError("order_number tidak valid")
    try:
        return _snap().transactions.status(order_number)
    except Exception as exc:
        body = getattr(exc, "api_response_dict", None) or {}
        if str(body.get("status_code")) == "404" or getattr(exc, "http_status_code", None) == 404:
            return None  # customer belum memilih metode di popup Snap
        log.warning("Midtrans status gagal order=%s: %s", order_number, exc)
        raise GatewayError("status_failed") from None


def map_status(response):
    """'paid' | 'pending' | 'failed' | 'challenge' dari transaction_status (+ fraud_status), seperti Modul 10."""
    status = (response or {}).get("transaction_status")
    fraud = (response or {}).get("fraud_status")
    if status == "capture":
        return "challenge" if fraud == "challenge" else ("paid" if fraud in (None, "accept") else "failed")
    if status == "settlement":
        return "paid"
    if status in ("cancel", "deny", "expire", "failure"):
        return "failed"
    return "pending"


def matches_order(response, order):
    """Jawaban Midtrans memang untuk pesanan ini dan nominalnya sama (cegah status pesanan lain dipakai)."""
    try:
        amount = Decimal(str(response.get("gross_amount")))
    except Exception:
        return False
    return response.get("order_id") == order.order_number and amount == Decimal(order.total_amount)
