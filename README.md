# Agent Construction Planning API

Starter backend untuk [frontend Construction Planning](https://github.com/GDGOC-wk-bgr/agent-construction-planning). Proyek ini memakai Python 3.13, FastAPI, Uvicorn, dan Pydantic Settings. Belum ada database, autentikasi, atau integrasi model AI.

## Menjalankan di Windows

Dari folder repo, siapkan lingkungan pengembangan sekali saja melalui CMD atau PowerShell.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Untuk menjalankan server lokal, gunakan perintah ini setiap kali mulai bekerja.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Menjalankan di macOS atau Linux

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Memeriksa API

- [Health check](http://127.0.0.1:8000/api/v1/health) mengembalikan HTTP 200 dan `{"status":"ok"}`.
- [Swagger UI](http://127.0.0.1:8000/docs) untuk mencoba endpoint.
- [OpenAPI](http://127.0.0.1:8000/openapi.json) untuk melihat skema API.

## Konfigurasi dan pengembangan

Server dapat dijalankan tanpa file `.env`. Untuk mengubah nama aplikasi atau origin frontend, salin `.env.example` ke `.env`, ubah nilainya, lalu mulai ulang server. Isi `CP_CORS_ORIGINS` dengan array JSON berisi origin lengkap tanpa garis miring di akhir. Nilai awal mengizinkan `http://localhost:3000` dan `http://127.0.0.1:3000`.

Buat router baru di `app/api/`, lalu daftarkan di `create_app()` dalam `app/main.py` dengan prefix `/api/v1`. Tambahkan tes di `tests/`.

## Pemeriksaan lokal

Jalankan dari folder repo. Di macOS atau Linux, ganti `.\.venv\Scripts\python.exe` dengan `python` setelah aktivasi.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```
