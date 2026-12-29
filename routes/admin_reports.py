"""Laporan transaksi admin — Figma 4.08 (issue #78).

Route ikut admin_bp, jadi dijaga require_admin (customer -> 403 + access_denied, tamu -> login).
Penjualan = pesanan Dibayar/Dikirim/Selesai, tanggal = saat dibayar (paid_at; pesanan lama tanpa paid_at
memakai created_at). Semua angka dari snapshot orders/order_items di server, bukan dari form.
Rentang tanggal dibaca sebagai WIB dan dibatasi maks. 366 hari supaya query tetap ringan.
"""
import csv
import io
from collections import OrderedDict
from datetime import datetime, time, timedelta, timezone

from flask import g, make_response, render_template, request
from sqlalchemy.orm import selectinload

from audit import WIB, catat
from extensions import db
from models import Order
from routes.admin import admin_bp
from routes.orders import PAYMENT_LABELS

SOLD_STATUSES = ("paid", "shipped", "completed")
STATUS_LABELS = {"paid": "Dibayar", "shipped": "Dikirim", "completed": "Selesai"}
QUICK_RANGES = OrderedDict([
    ("hari-ini", "Hari ini"), ("7-hari", "7 hari"), ("30-hari", "30 hari"),
    ("bulan-ini", "Bulan ini"), ("bulan-lalu", "Bulan lalu"),
])
MAX_DAYS = 366
PER_PAGE = 25
MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
CSV_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")  # awalan yang dijalankan sebagai rumus oleh Excel


def _today():
    return datetime.now(WIB).date()


def _quick_range(key, today):
    if key == "hari-ini":
        return today, today
    if key == "7-hari":
        return today - timedelta(days=6), today
    if key == "30-hari":
        return today - timedelta(days=29), today
    first = today.replace(day=1)
    if key == "bulan-lalu":
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    return first, today  # bulan-ini (bawaan)


def _parse_date(value):
    try:
        return datetime.strptime((value or "").strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _period():
    """(dari, sampai, kunci pintasan atau None, catatan). Input aneh tidak pernah bikin error."""
    today = _today()
    quick = request.args.get("rentang")
    start, end = _parse_date(request.args.get("dari")), _parse_date(request.args.get("sampai"))
    note = None
    if quick in QUICK_RANGES or not (start and end):
        if (request.args.get("dari") or request.args.get("sampai")) and quick not in QUICK_RANGES:
            note = "Tanggal tidak valid, ditampilkan bulan ini."
        quick = quick if quick in QUICK_RANGES else "bulan-ini"
        start, end = _quick_range(quick, today)
        return start, end, quick, note
    if start > end:
        start, end = end, start
    if end > today:
        end = today
        start = min(start, end)
    if (end - start).days + 1 > MAX_DAYS:
        start = end - timedelta(days=MAX_DAYS - 1)
        note = f"Rentang dibatasi {MAX_DAYS} hari terakhir dari tanggal akhir."
    return start, end, None, note


def _utc_bounds(start, end):
    """Batas [awal, akhir) dalam UTC dari tanggal WIB."""
    begin = datetime.combine(start, time.min, WIB).astimezone(timezone.utc)
    finish = datetime.combine(end + timedelta(days=1), time.min, WIB).astimezone(timezone.utc)
    return begin, finish


def _sale_at():
    return db.func.coalesce(Order.paid_at, Order.created_at)


def _sold_orders(start, end):
    begin, finish = _utc_bounds(start, end)
    sale_at = _sale_at()
    return db.session.execute(
        db.select(Order)
        .where(Order.status.in_(SOLD_STATUSES), sale_at >= begin, sale_at < finish)
        .options(selectinload(Order.items), selectinload(Order.user), selectinload(Order.payment))
        .order_by(sale_at.desc(), Order.id.desc())
    ).scalars().all()


def _local(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:  # SQLite (uji) menyimpan waktu tanpa zona; nilainya UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB)


def _sold_time(order):
    return _local(order.paid_at or order.created_at)


def _chart(orders, start, end):
    """Batang per hari (<= 62 hari) atau per bulan. Tinggi = persen dari batang tertinggi."""
    daily = (end - start).days + 1 <= 62
    buckets = OrderedDict()
    if daily:
        day = start
        while day <= end:
            buckets[day] = 0
            day += timedelta(days=1)
    else:
        month = start.replace(day=1)
        while month <= end:
            buckets[month] = 0
            month = (month + timedelta(days=32)).replace(day=1)
    for order in orders:
        sold = _sold_time(order).date()
        key = sold if daily else sold.replace(day=1)
        if key in buckets:
            buckets[key] += order.total_amount
    top = max(buckets.values(), default=0)
    bars = []
    for key, amount in buckets.items():
        label = str(key.day) if daily else f"{MONTHS[key.month - 1]} {str(key.year)[2:]}"
        full = f"{key.day} {MONTHS[key.month - 1]} {key.year}" if daily else f"{MONTHS[key.month - 1]} {key.year}"
        bars.append({
            "label": label, "full": full, "amount": amount,
            "height": max(int(amount * 100 / top), 2) if amount else 0,
        })
    peak = max(bars, key=lambda bar: bar["amount"]) if top else None
    return {"bars": bars, "daily": daily, "peak": peak}


def _summary(orders, start, end):
    total = sum((o.total_amount for o in orders), 0)
    count = len(orders)
    pairs = sum(item.quantity for o in orders for item in o.items)
    products = {}
    for o in orders:
        for item in o.items:
            row = products.setdefault(item.product_name, {"name": item.product_name, "qty": 0, "revenue": 0})
            row["qty"] += item.quantity
            row["revenue"] += item.subtotal
    best = sorted(products.values(), key=lambda p: (-p["qty"], -p["revenue"], p["name"]))[:5]

    begin, finish = _utc_bounds(start, end)
    cancelled = db.session.scalar(
        db.select(db.func.count(Order.id)).where(
            Order.status == "cancelled", Order.created_at >= begin, Order.created_at < finish)
    ) or 0
    length = (end - start).days + 1
    prev_begin, prev_finish = _utc_bounds(start - timedelta(days=length), start - timedelta(days=1))
    sale_at = _sale_at()
    previous = db.session.scalar(
        db.select(db.func.coalesce(db.func.sum(Order.total_amount), 0)).where(
            Order.status.in_(SOLD_STATUSES), sale_at >= prev_begin, sale_at < prev_finish)
    ) or 0
    change = round((total - previous) * 100 / previous) if previous else None
    return {
        "total": total, "count": count, "pairs": pairs, "product_count": len(products),
        "average": (total / count) if count else 0, "cancelled": cancelled,
        "previous": previous, "change": change, "best": best,
    }


def _label_period(start, end):
    if start == end:
        return f"{start.day} {MONTHS[start.month - 1]} {start.year}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day}–{end.day} {MONTHS[end.month - 1]} {end.year}"
    return f"{start.day} {MONTHS[start.month - 1]} {start.year} – {end.day} {MONTHS[end.month - 1]} {end.year}"


@admin_bp.route("/laporan")
def report():
    start, end, quick, note = _period()
    orders = _sold_orders(start, end)
    page = max(request.args.get("page", 1, type=int) or 1, 1)
    pages = max((len(orders) + PER_PAGE - 1) // PER_PAGE, 1)
    page = min(page, pages)
    rows = orders[(page - 1) * PER_PAGE: page * PER_PAGE]
    response = make_response(render_template(
        "admin/report.html",
        start=start, end=end, quick=quick, note=note, quick_ranges=QUICK_RANGES,
        period_label=_label_period(start, end), today=_today(),
        summary=_summary(orders, start, end), chart=_chart(orders, start, end),
        rows=rows, page=page, pages=pages, status_labels=STATUS_LABELS, sold_time=_sold_time,
    ))
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _cell(value):
    """Teks dari user (nama, dsb.) tidak boleh terbaca sebagai rumus di Excel (CSV/formula injection)."""
    if isinstance(value, str) and value.startswith(CSV_DANGEROUS):
        return "'" + value
    return value


def _number(value):
    return int(value) if value == int(value) else float(value)


@admin_bp.route("/laporan/export.csv")
def report_export():
    start, end, _quick, _note = _period()
    orders = _sold_orders(start, end)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Tanggal (WIB)", "No. pesanan", "Customer", "Email", "Barang", "Subtotal", "Ongkir",
                     "Total", "Status", "Metode bayar"])
    for o in orders:
        writer.writerow([_cell(value) for value in (
            _sold_time(o).strftime("%d-%m-%Y %H:%M"), o.order_number,
            o.user.name if o.user else "", o.user.email if o.user else "",
            sum(item.quantity for item in o.items), _number(o.subtotal), _number(o.shipping_cost),
            _number(o.total_amount), STATUS_LABELS.get(o.status, o.status),
            PAYMENT_LABELS.get(o.payment.method, o.payment.method) if o.payment else "",
        )])
    writer.writerow([])
    writer.writerow(["Total periode", f"{start:%d-%m-%Y} s.d. {end:%d-%m-%Y}", "", "", "", "", "",
                     _number(sum((o.total_amount for o in orders), 0)), f"{len(orders)} transaksi", ""])

    catat("report_exported", user=g.user, date_from=start.isoformat(), date_to=end.isoformat(),
          rows=len(orders), format="csv")
    response = make_response("\ufeff" + buffer.getvalue())  # BOM: Excel membaca UTF-8 dengan benar
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="laporan-pururuna-{start:%Y%m%d}-{end:%Y%m%d}.csv"')
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

