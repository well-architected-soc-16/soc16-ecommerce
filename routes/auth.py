import hashlib
import hmac
from datetime import timedelta
from functools import wraps

from flask import Blueprint, abort, current_app, render_template, redirect, url_for, flash, session, g, request
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash

from audit import catat
from extensions import db
from forms.auth import ChangePasswordForm, LoginForm, ProfileForm, RegisterForm
from models import AuditLog, Order, User, now_utc
from utils import current_path, redirect_local

auth_bp = Blueprint("auth", __name__)

MAX_FAILED = 5
LOCK_DURATION = timedelta(minutes=15)
DUMMY_HASH = generate_password_hash("dummy-password-penyeimbang-waktu")


def session_token(user):
    """Token sesi turunan password (#74): HMAC(SECRET_KEY, password_hash). Disimpan di cookie sesi;
    kalau password diganti, token di perangkat lain tidak cocok lagi -> sesi itu otomatis keluar.
    Tidak membocorkan hash (HMAC satu arah, kuncinya SECRET_KEY)."""
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, (user.password_hash or "").encode(), hashlib.sha256).hexdigest()[:32]


def start_session(user):
    session.clear()
    session.permanent = True  # pakai PERMANENT_SESSION_LIFETIME (habis setelah 30 menit diam)
    session["user_id"] = user.id
    session["pwt"] = session_token(user)


@auth_bp.before_app_request
def load_user():
    user_id = session.get("user_id")
    g.user = db.session.get(User, user_id) if user_id else None
    if g.user is not None and not g.user.is_active:
        session.clear()
        g.user = None
    if g.user is not None:
        token = session_token(g.user)
        if "pwt" not in session:  # sesi lama (sebelum #74): pasang token & batas 30 menit sekarang
            session.permanent = True
            session["pwt"] = token
        elif not hmac.compare_digest(session["pwt"], token):  # password sudah diganti di perangkat lain
            session.clear()
            g.user = None


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.user is None:
            flash("Silakan login terlebih dahulu.", "error")
            return redirect(url_for("auth.login", next=current_path()))
        return view(*args, **kwargs)
    return wrapper


def _home_for(user):
    return url_for("admin.dashboard") if user.is_admin else url_for("shop.index")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    form = RegisterForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()

        exists = db.session.execute(
            db.select(User.id).filter_by(email=email)
        ).scalar_one_or_none()
        if exists:
            catat("register_failed", email=email, reason="email_taken")
            flash("Email sudah terdaftar.", "error")
            return render_template("auth/register.html", form=form)

        user = User(name=form.name.data.strip(), email=email)
        user.set_password(form.password.data)
        db.session.add(user)

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            catat("register_failed", email=email, reason="email_taken")
            flash("Email sudah terdaftar.", "error")
            return render_template("auth/register.html", form=form)

        catat("register", user=user)
        flash("Pendaftaran berhasil. Silakan login.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form=form)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    # next hanya route lokal (cegah open redirect, lihat utils.redirect_local);
    # form tanpa action ikut mengirim query ini saat POST
    next_url = request.args.get("next")
    if g.user is not None:
        return redirect_local(next_url, _home_for(g.user))

    form = LoginForm()

    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = db.session.execute(
            db.select(User).filter_by(email=email)
        ).scalar_one_or_none()

        if user is not None and user.is_locked():
            catat("login_failed", user=user, reason="account_locked")
            flash("Terlalu banyak percobaan gagal. Coba lagi beberapa menit lagi.", "error")
            return render_template("auth/login.html", form=form)

        if user is None:
            # Tetap hitung hash supaya waktu respons sama (cegah enumerasi email)
            check_password_hash(DUMMY_HASH, form.password.data)
            catat("login_failed", email=email, reason="unknown_email")
            flash("Email atau password salah.", "error")
            return render_template("auth/login.html", form=form)

        if not user.check_password(form.password.data):
            user.failed_login_count += 1
            locked = user.failed_login_count >= MAX_FAILED
            if locked:
                user.locked_until = now_utc() + LOCK_DURATION
                user.failed_login_count = 0
            db.session.commit()
            catat("login_failed", user=user, reason="wrong_password")
            if locked:
                catat("account_locked", user=user, minutes=int(LOCK_DURATION.total_seconds() // 60))
            flash("Email atau password salah.", "error")
            return render_template("auth/login.html", form=form)

        if not user.is_active:
            # Password benar tapi akun nonaktif: tidak menambah hitungan gagal
            catat("login_failed", user=user, reason="account_inactive")
            flash("Email atau password salah.", "error")
            return render_template("auth/login.html", form=form)

        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now_utc()
        db.session.commit()

        start_session(user)
        catat("login_success", user=user)
        flash(f"Selamat datang, {user.name}.", "success")
        return redirect_local(next_url, _home_for(user))

    return render_template("auth/login.html", form=form)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    if g.user is not None:
        catat("logout", user=g.user)
    session.clear()
    flash("Anda sudah keluar.", "success")
    return redirect(url_for("auth.login"))


def _profile_context(tab, profile_form=None, password_form=None):
    pending = db.session.scalar(
        db.select(db.func.count(Order.id)).where(Order.user_id == g.user.id, Order.status == "pending_payment")
    ) or 0
    if profile_form is None:
        profile_form = ProfileForm(formdata=None, name=g.user.name, phone=g.user.phone)
    return dict(user=g.user, tab=tab, pending=pending, profile_form=profile_form,
                password_form=password_form or ChangePasswordForm(formdata=None))


def _admin_profile_context():
    """Figma 4.09: info akun + keamanan (login terakhir & IP, gagal login 24 jam) + aktivitas saya (audit log)."""
    last_login = db.session.execute(
        db.select(AuditLog).filter_by(user_id=g.user.id, event="login_success").order_by(AuditLog.created_at.desc()).limit(1)
    ).scalar_one_or_none()
    failed_24h = db.session.scalar(
        db.select(db.func.count(AuditLog.id)).where(
            AuditLog.user_id == g.user.id, AuditLog.event == "login_failed",
            AuditLog.created_at >= now_utc() - timedelta(hours=24))
    ) or 0
    activity = db.session.execute(
        db.select(AuditLog).filter_by(user_id=g.user.id).order_by(AuditLog.created_at.desc()).limit(8)
    ).scalars().all()
    idle = int(current_app.config["PERMANENT_SESSION_LIFETIME"].total_seconds() // 60)
    return dict(user=g.user, last_login=last_login, failed_24h=failed_24h, activity=activity, idle_minutes=idle)


def _deny_admin():
    """Admin tidak boleh ubah profil/password lewat web (fitur 2): hanya CLI server."""
    catat("access_denied", user=g.user, path=request.path)
    abort(403)


@auth_bp.route("/profil")
@login_required
def profile():
    # Lewat template supaya nama di-escape otomatis (sebelumnya f-string → XSS)
    if g.user.is_admin:
        return render_template("auth/profile_admin.html", **_admin_profile_context())  # Figma 4.09, baca-saja
    tab = request.args.get("tab", "pribadi")
    if tab not in ("pribadi", "akun"):
        tab = "pribadi"
    return render_template("auth/profile.html", **_profile_context(tab))


@auth_bp.route("/profil", methods=["POST"])
@login_required
def profile_update():
    if g.user.is_admin:
        _deny_admin()
    form = ProfileForm()
    if not form.validate_on_submit():
        return render_template("auth/profile.html", **_profile_context("pribadi", profile_form=form))
    changed = [f for f, new in (("name", form.name.data.strip()), ("phone", (form.phone.data or "").strip() or None))
               if getattr(g.user, f) != new]
    g.user.name = form.name.data.strip()
    g.user.phone = (form.phone.data or "").strip() or None
    db.session.commit()
    if changed:
        catat("profile_updated", user=g.user, fields=changed)
    flash("Profil berhasil diperbarui.", "success")
    return redirect(url_for("auth.profile"))


@auth_bp.route("/profil/password", methods=["POST"])
@login_required
def change_password():
    if g.user.is_admin:
        _deny_admin()
    form = ChangePasswordForm()
    if not form.validate_on_submit():
        return render_template("auth/profile.html", **_profile_context("akun", password_form=form))

    user = db.session.execute(db.select(User).filter_by(id=g.user.id).with_for_update()).scalar_one()
    if not user.check_password(form.old_password.data):
        # Sama seperti login gagal: dihitung & bisa mengunci akun (cegah tebak password lewat sesi curian)
        user.failed_login_count += 1
        locked = user.failed_login_count >= MAX_FAILED
        if locked:
            user.locked_until = now_utc() + LOCK_DURATION
            user.failed_login_count = 0
        db.session.commit()
        catat("password_change_failed", user=user, reason="wrong_old_password")
        if locked:
            catat("account_locked", user=user, minutes=int(LOCK_DURATION.total_seconds() // 60))
            session.clear()
            flash("Terlalu banyak percobaan gagal. Akun dikunci sementara, silakan masuk lagi nanti.", "error")
            return redirect(url_for("auth.login"))
        form.old_password.errors.append("Password lama salah.")
        return render_template("auth/profile.html", **_profile_context("akun", password_form=form))
    if user.check_password(form.new_password.data):
        db.session.rollback()
        form.new_password.errors.append("Password baru harus berbeda dari password lama.")
        return render_template("auth/profile.html", **_profile_context("akun", password_form=form))

    user.set_password(form.new_password.data)
    user.failed_login_count = 0
    db.session.commit()
    start_session(user)  # sesi ini tetap masuk dengan token baru; sesi di perangkat lain keluar
    catat("password_changed", user=user)
    flash("Password berhasil diganti. Perangkat lain otomatis keluar.", "success")
    return redirect(url_for("auth.profile", tab="akun"))
