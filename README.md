# Review Tracker

Dashboard lokal untuk memantau **rating dan jumlah ulasan Google Maps** di beberapa lokasi. Tambahkan tautan toko, pilih interval, lalu lihat perkembangan ulasan dari waktu ke waktu. Sinkronisasi berjalan di server meskipun tab dashboard ditutup.

## Fitur

- **Ringkasan** menampilkan jumlah toko, total ulasan, rata-rata rating per toko, dan pertumbuhan bersih.
- **Toko** menyediakan pencarian, filter status, sinkronisasi manual, serta kontrol jeda dan lanjutkan.
- **Aktivitas** menampilkan jumlah sinkronisasi berhasil per jam selama tujuh hari dan 20 percobaan terakhir.
- **Detail lokasi** memuat grafik harian, mingguan, bulanan, riwayat pengambilan data, dan log.
- Tampilan responsif dengan tema gelap dan terang. Pilihan tema tersimpan di browser.

## Mulai dengan Docker

Siapkan Git, Docker Engine, dan plugin Docker Compose. Untuk instalasi baru, jalankan perintah berikut.

```bash
git clone https://github.com/NicoIzumi30/review-track.git
cd review-track
docker compose up --build -d
docker compose ps
```

Buka http://localhost:8000. Dari laptop menuju VPS, gunakan SSH tunnel:
```bash
ssh -L 8000:127.0.0.1:8000 user@IP_VPS
```
Kemudian buka alamat localhost yang sama. Port sengaja di-bind ke loopback. Dashboard belum punya autentikasi/otorisasi, jadi **jangan expose ke internet publik**.

```bash
docker compose logs --tail=80 tracker
docker compose stop
docker compose start
```
Data persisten berada di volume `tracker-data`. Jangan gunakan `docker compose down -v` jika ingin mempertahankan data.

## Tanpa Docker

Python 3.12 direkomendasikan.
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install --with-deps chromium
uvicorn app:app --host 127.0.0.1 --port 8000 --workers 1
```

Pada Windows, aktivasi virtual environment menggunakan `.venv\Scripts\activate` dan jalankan `python -m playwright install chromium` (tanpa `--with-deps`).

SQLite tersimpan di `data/tracker.sqlite3`. Bisa override dengan environment variable `DB_PATH`. Browser custom opsional melalui `CHROMIUM_PATH`. Jangan gunakan beberapa worker Uvicorn atau reloader: scheduler berjalan di proses aplikasi.

## Cara menggunakan

1. Pilih Tambah toko, isi nama dan link **detail bisnis**, mis. format `https://maps.app.goo.gl/...` atau `https://www.google.com/maps/place/...`. Hindari link pencarian umum atau link formulir pemberian review.
2. Pilih interval menit atau jam. Default 6 jam, minimum 5 menit dan maksimum 30 hari; gunakan frekuensi serendah yang diperlukan (6–24 jam disarankan).
3. Sync pertama otomatis masuk antrean. Setelah sukses, snapshot pertama menjadi baseline.
4. Klik nama toko untuk membuka grafik (harian/mingguan/bulanan), perubahan bersih terhadap baseline, riwayat snapshot, dan log.
5. Sync manual menggunakan tombol Sync; percobaan ulang manual minimal 5 menit dari percobaan sebelumnya.
6. Pause menghentikan pengambilan terjadwal berikutnya. Job yang sudah berjalan tidak dibatalkan. Resume melanjutkan automation.
7. Nama dan interval dapat diubah. URL terkunci setelah snapshot pertama agar lokasi tidak tercampur; untuk lokasi baru, buat toko baru.
8. Hapus toko akan menghapus semua snapshot dan log terkait secara permanen.

## Cara kerja

- FastAPI melayani dashboard HTML/CSS/JS dan API JSON.
- Satu thread scheduler bawaan Python membaca pekerjaan yang jatuh tempo dari SQLite setiap 2 detik.
- Hanya satu collector berjalan pada satu waktu. Tidak ada Redis, Celery, Jinja, APScheduler, npm, atau proses build frontend.
- Playwright Chromium membuka link Maps asli dan mencoba membaca ringkasan rating + review dari bagian header overview publik (selector F7nice). Jika jumlah ulasan tidak tersedia, collector juga memeriksa ringkasan lain dan HTML iframe Google Maps Embed tanpa kunci API. Data dari iframe harus memiliki CID dan rating yang cocok. Jika nama berbeda karena terjemahan, ID lengkap dari URL Maps juga harus cocok dalam rekaman lokasi yang sama. Pembaruan angka pada peta sematan bisa tertunda.
- Snapshot sukses ditulis ke SQLite, jadwal berikutnya dihitung sejak selesai; error tidak menimpa data sebelumnya.
- Jika CAPTCHA, halaman persetujuan atau HTTP 401/403/429 terdeteksi, automation dijeda. Tidak ada stealth, proxy rotasi, akses akun, atau bypass. Lanjutkan hanya bila akses memang diizinkan.
- Jadwal persisten saat restart. Job yang terputus ditandai dan dijadwalkan ulang.
- Dashboard memperbarui tampilan setiap 5 detik. Jadwal pengambilan ulasan mengikuti interval tiap toko.
- Grafik menggunakan snapshot terakhir pada setiap hari, minggu (Senin–Minggu), bulan menurut timezone browser. Maksimum 90 periode terakhir ditampilkan. Periode tanpa snapshot tidak diisi data palsu.
- Semua waktu disimpan sebagai Unix timestamp UTC, ditampilkan mengikuti timezone browser.

## Batasan penting

Ini MVP eksperimental. Hasil di lokasi dan lingkungan lain bisa berbeda. Struktur halaman Maps dapat berubah, cookie-consent/CAPTCHA dapat membatasi akses, dan akun tanpa rating belum didukung. Collector sengaja gagal tanpa menyimpan snapshot apabila ringkasan tidak ditemukan. Jika layout berubah, sesuaikan selector secara manual, jangan mencoba melewati pembatasan akses.

Pastikan ketentuan penggunaan sumber data mengizinkan pengambilan otomatis dan penyimpanan historis untuk tujuanmu sebelum menyalakan automation. Frekuensi rendah tidak berarti scraping otomatis diizinkan. Aplikasi ini tidak membuat klaim izin Google atau menjamin stabilitas scraper.

Baseline adalah snapshot pertama yang berhasil, **bukan rekonstruksi histori sebelum pendaftaran**. Pertumbuhan = total terbaru dikurangi total baseline (nilai dapat negatif jika review dihapus). Menggunakan URL langsung berarti tidak bisa menghitung tap NFC, scan QR, conversion rate, atau mengatribusikan review kepada kartu.

Tidak ada login, multi-tenant, notifikasi, isi ulasan, maupun data historis sebelum snapshot pertama. Backup, retensi dan keamanan production belum menjadi bagian dari MVP.

## Pengujian

```bash
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Pengujian mencakup parser, validasi URL, CRUD, snapshot, pause/resume, kondisi blocked, scheduler dengan collector stub, dan fixture HTML lokal (memerlukan Chromium). Fixture browser dilewati bila Chromium tidak tersedia. Live Maps tidak dipanggil oleh automated tests.

API docs tersedia di http://localhost:8000/docs.

## Pemecahan masalah

| Gejala | Langkah pemeriksaan |
| --- | --- |
| Docker tidak mengenali `compose` | Pasang plugin Docker Compose dan cek `docker compose version`. |
| Toko belum memiliki data | Klik nama toko dan periksa log. Pastikan tautan membuka detail satu lokasi. |
| Rating ada, jumlah ulasan kosong | Periksa halaman Maps tanpa login. Jika jumlah tidak tersedia atau identitas lokasi berbeda, data terakhir dipertahankan. |
| Status akses dibatasi | Biarkan sinkronisasi dijeda sampai akses kembali diizinkan. |
| Perubahan kode belum terlihat | Jalankan `docker compose up -d --build` dari folder proyek, lalu muat ulang browser. |

## Struktur proyek

```text
review-track/
  app.py             API dan automation scheduler
  collector.py       Collector Playwright
  db.py              SQLite schema, snapshot dan antrean
  static/            Dashboard HTML, CSS dan JS
  tests/             Automated tests
  requirements.txt
  requirements-dev.txt
  Dockerfile
  compose.yaml
  README.md
```

Ikon antarmuka menggunakan [Lucide](https://lucide.dev/). Lihat [lisensi ikon](static/lucide-LICENSE.txt).
