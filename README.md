# Gending Hi-Fi Studio

Aplikasi streaming musik modern berbasis **FastAPI** dengan sistem autentikasi wajib login, dukungan **Gending PRO**, **Home & Dashboard**, sinkronisasi favorit per akun, lirik, dan karaoke.

## Fitur Utama
- **Autentikasi Akun (Sign In & Sign Up):** Penyimpanan aman berbasis SQLite dengan enkripsi sandi `PBKDF2-SHA256`.
- **Gending Premium (PRO):** Aktivasi voucher (`GENDINGPRO`), unduh audio offline, dan *Sleep Timer* otomatis.
- **Home & Dashboard Terintegrasi:** Pencarian artis/album/lagu, mix suasana instan, dan sinkronisasi koleksi favorit.

## Cara Menjalankan di Lokal
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python app.py
