# CLAUDE.md — Konteks proyek untuk Claude Code

Aplikasi e-commerce **Pururuna** (toko sepatu) untuk PBL RKS-316 "Well Architected SOC 16".
Berjalan di **srv-web (DMZ)**, database di **srv-db** (PostgreSQL). Tim lain memantau log aplikasi lewat Wazuh (SOC).

## Pembagian peran

- **Claude Code**: menulis dan mengubah kode di repo ini (backend, model, route, form, template sesuai instruksi).
- **Desain tampilan TIDAK ditentukan di sini.** Acuan desain ada di Figma dan dikirim terpisah per fitur.
  Jangan mendesain ulang tampilan atas inisiatif sendiri; kalau membuat template baru, ikuti gaya yang sudah ada
  (hitam-putih, Tailwind hasil build lokal, font Barlow / Barlow Condensed dari `static/fonts/`).
- **Developer (manusia)**: menjalankan migrasi, menguji di browser, commit, push, dan membuat PR.
  **Jangan commit atau push.**

## Stack

Flask 3 (app factory + blueprint), Flask-SQLAlchemy 3 / SQLAlchemy 2 (gaya `db.select`), Flask-Migrate (Alembic),
Flask-WTF (CSRF), Jinja2, PostgreSQL 16 (driver `psycopg` 3), Gunicorn di belakang Nginx (produksi).
Dev: WSL Ubuntu, database `ecommerce`, user `ecom` (bukan superuser).

## Struktur

```
app.py            create_app(), filter template (rupiah, wib, tanggal, desimal, nama_singkat, inisial, color_label,
                  color_hex, size_us_uk), global template wishlist_ids(), cart_count(), current_path(), url_with()
config.py         Config dari .env (SECRET_KEY & DATABASE_URL wajib)
extensions.py     db (dengan naming_convention), migrate, csrf
audit.py          catat(event, user=None, email=None, **detail) → DB + file JSON (dibaca Wazuh)
utils.py          buat_slug, slug_unik, safe_next (cegah open redirect), current_path, url_with
commands.py       flask buat-admin, flask seed, flask seed-ulasan
models/           user, product (Brand, ProductGroup, Product, ProductColor, ProductSize, COLORS, convert_size), cart,
                  order (Order, OrderItem, Payment), review (Review, ReviewPhoto), wishlist (WishlistItem), audit_log
routes/           auth (tanpa prefix), admin (/admin), shop (tanpa prefix, termasuk "/"), wishlist (/wishlist),
                  cart (/keranjang)
forms/            auth, admin
templates/        Jinja2; komponen di templates/components/ (urutan daftar: sort_dropdown, bukan <select>;
                  jumlah: stepper)
docs/             erd.md + erd.png (skema v3), fitur.md (13 fitur + tambahan + layar Figma), desain-*.md (spesifikasi Figma)
```

## Acuan wajib

- **Skema database: `docs/erd.md`.** Model harus selalu sama dengan ERD. Kalau model diubah, ERD ikut diperbarui.
- **Daftar fitur & urutan: `docs/fitur.md`.**
- **Alur kerja tim: `CONTRIBUTING.md`.**

## Konvensi penamaan

- Tabel, kolom, nama fungsi, variabel Python, key `detail` audit log, dan **nilai status**: **bahasa Inggris** (snake_case).
- **URL dan semua teks yang dilihat pengguna: bahasa Indonesia** (`/produk`, `/admin/brand`, "Stok habis").
- Nilai status diterjemahkan di template, contoh `pending_payment` → "Menunggu bayar".
- Whitelist nilai (ROLES, AUDIENCES, PRODUCT_TYPES, COLORS, ORDER_STATUSES, PAYMENT_STATUSES, PAYMENT_METHODS) didefinisikan
  sekali di `models/` dan dipakai ulang untuk CHECK constraint (`sql_in`), pilihan form, dan validasi filter.
- Nama constraint jangan ditulis manual lengkap; `naming_convention` di `extensions.py` yang membentuknya
  (cukup `db.CheckConstraint("price >= 0", name="price")`). **Kecuali UNIQUE/Index multi-kolom**: konvensinya hanya
  memakai kolom pertama, jadi tulis lengkap, mis. `uq_reviews_user_id_product_id`.
- Waktu disimpan UTC (`now_utc()` dari `models`), ditampilkan WIB lewat filter `|wib`.

## Data produk: warna, ukuran, spesifikasi, ulasan, wishlist (#30, #32)

- **Warna** = 17 kunci tetap di `COLORS` (`models/product.py`), urutan sesuai Figma; nilai DB bahasa Inggris →
  (label Indonesia, hex bulatan): `black` Hitam, `white` Putih, `grey` Abu-abu, `cream` Krem, `brown` Cokelat,
  `red` Merah, `maroon` Maroon, `pink` Pink, `orange` Oranye, `yellow` Kuning, `green` Hijau, `blue` Biru,
  `light_blue` Biru muda, `navy` Navy, `purple` Ungu, `silver` Perak, `gold` Emas.
  Satu produk punya **1–3 warna** di tabel `product_colors` (UNIQUE produk+warna, CHECK `ck_product_colors_color`);
  min 1 / maks 3 (`MAX_COLORS`) dicek di form, bukan DB. `products.color` sudah **tidak ada** (#32): pakai
  `product.colors` / `product.color_keys` (urut id) dan `selectinload(Product.colors)` kalau ditampilkan di daftar.
  Di template pakai `|color_label` dan `|color_hex` (mis. `p.color_keys | map('color_label') | join(' / ')`),
  jangan tampilkan nilai mentah. `order_items.color` (snapshot label gabungan, maks 60) tanpa CHECK.
- **Ukuran** = EU bulat atau `.5`, rentang 16–50 (termasuk anak), disimpan teks (`"28.5"`, `"40"`; `"50.5"` tidak). Validasi di
  `parse_sizes` (forms/admin.py) dan CHECK regex `ck_product_sizes_size` (PostgreSQL). Urutkan sebagai angka
  (`db.cast(ProductSize.size, db.Numeric)`), jangan sebagai string. US/UK hanya perkiraan lewat `convert_size()` /
  filter `|size_us_uk` (pria/unisex, EU 35–50), tanpa tabel DB.
- **Spesifikasi** (#32): `products.material`, `fit`, `sku` (UNIQUE, kosong → NULL, huruf besar; dobel ditolak
  dengan pesan Indonesia lewat cek awal + tangkap `IntegrityError`), `is_limited` (server_default false).
- **`reviews`**: satu ulasan per user per produk (UNIQUE), `rating` CHECK 1–5, `comment` maks 1000 (validasi form),
  `order_id` SET NULL, `size` snapshot. Hanya pembeli dengan pesanan `completed` (Figma 3.01).
  **`review_photos`**: maks 3 per ulasan (form), `filename` UNIQUE, aturan upload sama dengan bukti bayar. **`wishlist_items`**: UNIQUE (user, produk). Keduanya CASCADE ke user & produk; relasi ORM
  hanya dari sisi anak. Wishlist sudah jalan (#34). Ulasan (#70): tulis (`POST /produk/<slug>/ulasan`),
  ubah/hapus milik sendiri (`/ulasan/<id>/ubah|hapus`, id + user_id, lainnya 404), foto disajikan `/ulasan/foto/<nama>`
  (hanya yang tercatat & produk aktif), file di `REVIEW_UPLOAD_DIR` (default `instance/foto-ulasan`), maks 1600 px, tanpa EXIF.
- **Migrasi yang menambah CHECK ke tabel lama ditulis manual** (autogenerate tidak mendeteksinya); ubah data lama
  **sebelum** CHECK dibuat.

## Aturan keamanan (wajib di setiap fitur)

- **Otorisasi admin** hanya lewat `@admin_bp.before_request require_admin`. Jangan buat decorator admin kedua.
  Akses ditolak dicatat `access_denied`.
- **Cek kepemilikan (IDOR)**: data milik user (keranjang, pesanan, bukti bayar) selalu difilter `user_id == g.user.id`.
- **Harga, subtotal, total dihitung ulang di server.** Jangan pernah memakai harga dari form/browser.
- **Stok** hanya di `product_sizes.stock`; dikurangi saat checkout dalam satu transaksi dengan `SELECT ... FOR UPDATE`;
  dikembalikan saat pesanan dibatalkan.
- **Snapshot** nama, ukuran, warna, harga ke `order_items` saat checkout.
- **Upload file** (bukti bayar, gambar produk): cek ekstensi + MIME (`puremagic`) + `secure_filename` + maks 2 MB,
  simpan dengan nama acak **di luar folder static/web root**, sajikan lewat route yang cek hak akses.
- **Info bukti bayar**: `payments.proof_original_name` (disanitasi, hanya tampilan, jangan dipakai sebagai path),
  `proof_mime` hasil deteksi `puremagic`, `proof_size` byte (CHECK > 0).
- **Upload ulang bukti bayar** setelah ditolak: **update baris `payments` yang sama** (`order_id` UNIQUE), jangan buat baris baru.
- **Redirect `next`** (login, toggle wishlist) hanya lewat `safe_next()`: path lokal saja, URL absolut / `//` / `\` ditolak.
- **Keranjang** (#35): hanya role customer (admin membuka `/keranjang` → dashboard admin + flash "Akun admin tidak memakai
  keranjang."; admin mengirim POST → 403 + `access_denied`; tombol & ikon disembunyikan); semua query
  `Cart.user_id == g.user.id` (item orang lain → 404); harga selalu `products.price` saat ini (keranjang tidak menyimpan
  harga); badge header, judul "N produk", dan jumlah barang/subtotal **tidak menghitung produk yang disembunyikan**
  (barisnya tetap tampil agar bisa dihapus); `quantity` bilangan bulat 1–stok; ukuran sama ditambah lagi → dijumlah, dibatasi stok; item bermasalah
  (produk disembunyikan / stok habis / jumlah > stok) ditandai, **tidak** diubah diam-diam. Stok baru dikurangi saat checkout.
- **Wishlist**: hanya role customer (admin membuka `/wishlist` → dashboard admin + flash; admin POST → 403 +
  `access_denied`; tombol ♡ disembunyikan); tamu → Masuk dengan `next`;
  form kirim `aksi=simpan|hapus` eksplisit (klik ganda tidak membatalkan); produk tersembunyi → 404 & tidak ditampilkan.
- **Input query** (filter, urutan, pencarian) divalidasi dengan whitelist; pencarian pakai `icontains(..., autoescape=True)`.
- **Output** selalu lewat template Jinja (autoescape). Jangan return f-string berisi data user. Jangan pakai `|safe` untuk data user.
- **Semua form pakai CSRF** (Flask-WTF). Aksi yang mengubah data wajib POST.
- **Password**: hash Werkzeug; tidak pernah dicatat di log/audit; login gagal pakai `DUMMY_HASH` untuk menyamakan waktu respons.
- **Penguncian akun** disimpan di `users.failed_login_count` + `locked_until` (bukan di memori), supaya berlaku di semua worker Gunicorn.
- **Ganti password/email admin hanya lewat CLI server**, bukan form web. Customer boleh ganti password (minta password lama).
- **Hapus akun = anonimisasi**: email → `deleted-{id}@deleted.invalid`, name → "Akun dihapus", phone/address → NULL,
  password diacak, `is_active=False`, keranjang dihapus. Baris user dan pesanannya tetap ada.
- **Halaman error** (404/403/500) tidak menampilkan stack trace. `errors.py` (#72): 400 (termasuk CSRF)/403/404/405/500
  pakai `templates/errors/error.html` (berdiri sendiri, tanpa query DB). 500 = kode kejadian acak, sama di halaman,
  log `ecommerce.errors` (traceback) dan audit `server_error` (`incident`, `path`, `method`, `error`).
- **Jangan hardcode rahasia atau data pribadi** (nomor HP, password, key) di kode. Semua lewat `.env`.
- `TRUST_PROXY=1` hanya kalau berjalan di belakang Nginx (ProxyFix untuk IP asli di audit log).
- `SESSION_COOKIE_SECURE=1` di server (HTTPS); di laptop tetap `0` supaya login lewat `http://127.0.0.1` masih jalan.

## Pengiriman (#62)

- Kurir & ongkir tetap di `SHIPPING_METHODS` (`models/order.py`): `store` (Kurir Pururuna khusus Batam, gratis, tanpa resi),
  `sicepat_reg`, `jnt_ez`, `jne_reg`. Ongkir **selalu** diambil server dari tabel ini (bukan dari form). Tanpa API ongkir
  (srv-web di DMZ tanpa internet). Ubah tarif = ubah dict + `courier` CHECK di migrasi bila kunci bertambah.
- `orders.courier` (CHECK, NULL = pesanan sebelum #62), `orders.tracking_number` (diisi admin saat Dikirim; wajib untuk
  ekspedisi, format `TRACKING_PATTERN`). Template memakai global `SHIPPING_METHODS`.

## Kebijakan & retensi log (#80)

- `/kebijakan` (shop_bp, Figma 3.10): Privasi, Keamanan transaksi, Pengembalian, Log aktivitas. Angka (kunci akun,
  sesi diam, retensi log) diambil dari kode (`MAX_FAILED`, `LOCK_DURATION`, `PERMANENT_SESSION_LIFETIME`,
  `LOG_RETENTION_DAYS`) supaya halaman tidak bohong bila nilainya diubah. Ubah `POLICY_UPDATED` di `routes/shop.py`
  setiap isi kebijakan berubah. Tautan di footer & halaman daftar.
- `flask hapus-log-lama`: hapus `audit_logs` > 90 hari (minimal `--hari 30`), bertahap per 5000 baris, lalu catat
  `audit_log_purged` (`rows`, `older_than_days`, `cutoff`). File `logs/audit.log` dirotasi per ukuran (5 x 5 MB), bukan per hari.
- Deploy: jadwalkan harian di srv-web, mis. cron user aplikasi
  `15 2 * * * cd /srv/pururuna && .venv/bin/flask --app app hapus-log-lama >> logs/retensi.log 2>&1`
  (versi Docker: `docker compose run --rm web flask --app app hapus-log-lama`).

## Laporan transaksi (#78)

- `/admin/laporan` + `/admin/laporan/export.csv` (`routes/admin_reports.py`, ikut `require_admin`). Penjualan =
  status paid/shipped/completed, tanggal = `coalesce(paid_at, created_at)` dalam WIB. Pesanan batal hanya dihitung jumlahnya.
- Rentang: `?rentang=hari-ini|7-hari|30-hari|bulan-ini|bulan-lalu` atau `?dari=YYYY-MM-DD&sampai=...`; input aneh ->
  bulan ini, dari>sampai ditukar, tanggal akhir maks. hari ini, maks. 366 hari.
- Grafik batang CSS: tinggi lewat kelas `.bar-h-0..100` di `input.css` (CSP melarang `style=` inline). Per hari bila
  <= 62 hari, selain itu per bulan.
- CSV: UTF-8 BOM (Excel), sel teks berawalan `= + - @ TAB CR` diberi `'` (formula injection), `no-store`,
  audit `report_exported` (`date_from`, `date_to`, `rows`, `format`). Figma menyebut .xlsx -> sengaja CSV (tanpa library).

## Nota pesanan (#75)

- `/pesanan/<n>/nota` (pemilik saja, lainnya 404) dan `/admin/pesanan/<n>/nota`; hanya status paid/shipped/completed
  (lainnya 404). Satu fungsi `render_invoice()` di `routes/orders.py` untuk keduanya, header `private, no-store`.
- `templates/shop/invoice.html` berdiri sendiri (tanpa header/footer toko), A4 lewat `@page` di `input.css`; tombol cetak
  lewat `static/js/cetak.js` (CSP, tanpa onclick). Data dari snapshot `orders`/`order_items`.
- Kop dari `.env`: `STORE_ADDRESS` (bawaan Jl. Ahmad Yani), `STORE_PHONE`, `STORE_SITE` (kosong = disembunyikan).
  Email akun terhapus (`@deleted.invalid`) tidak dicetak.

## Profil & sesi (#74)

- `/profil`: customer = Pengaturan (tab pribadi: nama/HP; tab akun: email baca-saja + ganti password; tab Alamat ->
  buku alamat). Admin = profil baca-saja (Figma 4.09); POST ubah profil/password oleh admin -> 403.
- Ganti password: password lama salah dihitung seperti login gagal (kunci setelah `MAX_FAILED`). Sesi menyimpan
  `pwt` = HMAC(SECRET_KEY, password_hash); setelah password diganti, sesi di perangkat lain tidak cocok -> keluar.
- Sesi permanen dengan `PERMANENT_SESSION_LIFETIME` 30 menit diam (`SESSION_IDLE_MINUTES`), dicek server (cookie
  bertanda tangan + stempel waktu). Jenis kelamin/tanggal lahir/foto profil di Figma sengaja tidak dibuat.

## Buku alamat (#64)

- Tabel `addresses` (`models/address.py`), route `routes/addresses.py` (`/akun/alamat`): hanya customer, semua query
  `id` + `user_id` (alamat orang lain 404), maks `MAX_ADDRESSES` = 5, satu alamat utama (UNIQUE parsial
  `uq_addresses_user_id_default`; baris user dikunci FOR UPDATE saat tambah/jadikan utama).
- Checkout: `address_id` = id alamat tersimpan atau `new`; data penerima **disalin** ke `orders` (snapshot, tanpa FK),
  id milik user lain ditolak "Alamat tidak ditemukan". Alamat baru bisa disimpan (`save_address`).

## Audit log

- Panggil `catat("event_name", user=..., **detail)` untuk aksi penting. Event & key detail bahasa Inggris.
- Event yang sudah ada: `register`, `register_failed`, `login_success`, `login_failed`, `account_locked`, `logout`,
  `access_denied`, `brand_created/updated/deleted`, `product_created/updated/shown/hidden/deleted`,
  `payment_verified`, `payment_rejected`, `order_cancelled` (`by`: customer/admin), `order_status_changed` /
  `order_status_rejected` (`status_from`, `status_to`; #58; saat Dikirim + `courier`, `tracking_number` #62).
  Kelola user (#68): `user_deactivated`, `user_activated`, `user_unlocked`, `user_deleted` (`target_user_id`, `target_role`,
  tanpa data pribadi korban; `via`: cli bila dari server), `user_action_rejected` (`action`, `reason`: self | target_admin).
  Retensi (#80): `audit_log_purged` (`rows`, `older_than_days`, `cutoff`, `via`: cli).
  Laporan (#78): `report_exported` (`date_from`, `date_to`, `rows`, `format`).
  Profil (#74): `profile_updated` (`fields`), `password_changed` (`via`: cli dari server), `password_change_failed`.
  Ulasan (#70): `review_created`, `review_updated`, `review_deleted` (`product_id`, `review_id`, `rating`, `photos`).
- **Akun admin lain** tidak bisa dinonaktifkan/diaktifkan/dihapus dari web (403, least privilege), hanya buka kunci;
  pakai `flask nonaktifkan-admin <email>` / `flask aktifkan-admin <email>` di server (admin aktif terakhir ditolak).
- Nilai `reason`: `wrong_password`, `unknown_email`, `account_locked`, `account_inactive`, `email_taken`.
- Format baris JSON di file log **jangan diubah** tanpa koordinasi dengan tim SOC (dipakai rule Wazuh).

## Keputusan yang sudah diambil

- Filter & urutan katalog (brand, harga, ukuran, warna, untuk, jenis) **ditunda**; dikerjakan bersama tampilan katalog dari Figma.
- `product_groups` dibatasi per brand (`brand_id`); varian warna = produk dengan `group_id` sama.
- Ukuran memakai EU bulat atau .5 (16–50 sejak #32); diurutkan sebagai angka.
- Warna produk multi (1–3) di `product_colors` (#32); pembatalan pesanan menyimpan `cancelled_at` + `cancel_reason`;
  login berhasil mengisi `users.last_login_at`.
- Retensi audit log 90 hari (perintah `flask hapus-log-lama`) **belum dibuat**.
- Lupa password customer butuh SMTP → **belum dibuat**.
- Nama penulis ulasan tampil "Nama depan + inisial belakang" (`|nama_singkat`), akun terhapus → "Akun dihapus".

## TODO (belum disepakati / belum dibuat)

- **Teks "Garansi tukar ukuran 3 hari"** (akordeon detail produk, kotak "Belanja aman" beranda) **belum disepakati tim**.
  Tampil sesuai Figma; ubah/hapus kalau kebijakan berbeda.
- Tombol "Lanjut ke checkout" di keranjang masih nonaktif "(segera hadir)" sampai checkout dibuat.
- Tautan "Panduan ukuran" dan halaman kebijakan masih `#`.
- Foto produk belum disajikan (butuh route penyaji file di luar web root); sementara kotak abu. Foto ulasan sudah (#70).

## Perintah

```bash
flask --app app run --debug           # dev saja, JANGAN --debug di server
flask --app app db migrate -m "..."   # setelah ubah model
flask --app app db upgrade
flask --app app seed                  # data contoh + ulasan (hanya jika tabel produk kosong)
flask --app app seed-ulasan           # ulasan contoh untuk DB dev yang sudah berisi (sekali saja)
flask --app app buat-admin
flask --app app ganti-password-admin <email> # password admin hanya diganti dari server (#74)
flask --app app hapus-log-lama [--hari 90] [--coba]  # retensi log audit, jalankan harian (cron) di server (#80)
flask --app app nonaktifkan-admin <email>   # akun admin hanya diubah dari server (#68)
flask --app app aktifkan-admin <email>
```

Jangan ubah tabel langsung lewat `psql`; semua perubahan skema lewat migrasi.

## Header keamanan & uji

- `app.py` → `SECURITY_HEADERS` lewat `@app.after_request` (semua respons, termasuk `/static` dan error):
  CSP ketat (`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none';
  base-uri 'self'; form-action 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: geolocation=(), camera=(), microphone=()`.
- **HSTS di Nginx**, bukan di aplikasi. Jangan melonggarkan CSP (`'unsafe-inline'`, domain luar); pindahkan kode ke `static/`.
- Mode `--debug`: halaman debugger Werkzeug ikut kena CSP (tombol interaktifnya tidak jalan) — wajar.
- Uji (laptop saja, `pytest` tidak dipasang di server):
  ```bash
  pip install -r requirements-dev.txt
  pytest                                   # tanpa DB: header + cek template
  TEST_DATABASE_URL=postgresql+psycopg://ecom:...@localhost/ecommerce pytest   # + halaman utama (hanya GET)
  ```

## CSS (Tailwind standalone CLI, tanpa Node)

Semua aset dari `/static` sendiri supaya CSP ketat (`default-src 'self'`) bisa dipakai dan tampilan jalan di srv-web (DMZ, tanpa internet).
**Dilarang:** CDN (Tailwind, font, JS), `<script>` inline, atribut `style="..."`, `on*=` di HTML, `<iframe>` pihak ketiga.

- Sumber: `static/src/input.css` (font lokal, `@tailwind`, kelas `.swatch-<warna>`) + `tailwind.config.js`.
- Hasil: `static/css/app.css` (**di-commit**, jangan diedit langsung). Binary CLI di `bin/` (**tidak** di-commit).
- Unduh sekali (Linux/WSL x64, Tailwind v3.4.17):
  ```bash
  mkdir -p bin
  curl -sSL -o bin/tailwindcss https://github.com/tailwindlabs/tailwindcss/releases/download/v3.4.17/tailwindcss-linux-x64
  chmod +x bin/tailwindcss
  ```
- Build setiap kali template/JS menambah kelas baru (atau `--watch` saat ngoding):
  ```bash
  ./bin/tailwindcss -i static/src/input.css -o static/css/app.css --minify
  ./bin/tailwindcss -i static/src/input.css -o static/css/app.css --watch
  ```
- Warna dinamis: pakai kelas `swatch-{{ kunci_warna }}` (17 warna `COLORS`); warna baru di `COLORS` → tambah juga di `input.css`.
- Lebar dinamis (persen): atribut `data-width="92.0"`, diisi `static/js/lebar.js` (JS boleh mengubah `element.style`, CSP tidak memblokir).
- Kelas Tailwind harus ditulis utuh di template (jangan dirangkai, mis. `"bg-" ~ warna`) supaya terdeteksi saat build.

## Git

- Satu issue = satu branch (`feat/`, `fix/`, `refactor/`, `docs/`, `chore/`), dibuat dari `main`.
- PR berisi `Closes #<issue>` dan `Refs #7`. Push langsung ke `main` diblokir.
- **Jangan pernah** commit `.env`, `logs/`, gambar produk/banner berhak cipta (`static/img/*`), `*.session.sql`, `*:Zone.Identifier`.
- Developer menambahkan file satu per satu (`git add <file>`), bukan `git add .`.

## Saat menyelesaikan tugas

Laporkan: daftar file yang berubah, apa yang sudah dicek, dan apa yang perlu diuji developer di PostgreSQL/browser.

## Checkout & bukti bayar (#37)
- Harga, jumlah, total selalu dihitung ulang server dari keranjang + `products.price`; stok dikurangi dalam satu transaksi dengan `product_sizes` dikunci `FOR UPDATE` (urut id).
- Pesanan customer dicari dengan `order_number` **dan** `user_id` (pesanan orang lain = 404).
- File bukti: hanya lewat `payments.save_proof` (cek isi dengan Pillow, simpan ulang tanpa EXIF, nama acak) ke `PAYMENT_UPLOAD_DIR` (default `instance/bukti-bayar`, tidak ikut git). Disajikan hanya lewat route admin `/admin/pembayaran/<id>/bukti`. Jangan pindahkan ke `static/`.
- Uji yang menulis data memakai SQLite di memori lewat `create_app(test_config)` (lihat `tests/test_checkout.py`), bukan database dev.

## Midtrans Snap Sandbox (#54)
- Semua panggilan lewat `midtrans_gateway.py` (hanya Sandbox, timeout 15 dtk, error Midtrans hanya ke log). Jangan panggil `midtransclient` langsung dari route.
- Nominal/item ke Midtrans selalu dari `orders`/`order_items`; status "lunas" hanya dari jawaban server Midtrans + `matches_order` (order_id & nominal). Callback popup Snap di browser tidak dipercaya.
- CSP longgar HANYA di halaman bayar pesanan Midtrans (`MIDTRANS_CSP` di `routes/checkout.py`), terbatas domain `*.sandbox.midtrans.com`; halaman lain tetap CSP ketat.
- `MIDTRANS_SERVER_KEY` rahasia: hanya di `.env`. Uji memakai `FakeSnap` (tests/test_midtrans.py), tanpa internet.
