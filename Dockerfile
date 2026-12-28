FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# User non-root (UID/GID 1000 selaras dengan user host di srv-web untuk bind-mount log & upload)
RUN groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin appuser

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY . .

# Siapkan folder runtime milik appuser (izin 700 untuk upload privat di luar static/)
RUN mkdir -p logs instance/bukti-bayar instance/foto-ulasan instance/foto-produk \
    && chown -R appuser:appuser /app/logs /app/instance \
    && chmod 700 instance/bukti-bayar instance/foto-ulasan instance/foto-produk

USER appuser

EXPOSE 8000

CMD ["gunicorn", "--workers", "2", "--bind", "0.0.0.0:8000", "--access-logfile", "-", "--error-logfile", "-", "app:create_app()"]
