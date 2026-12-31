# TenderMate Backend — Agent & Team Setup Guide (`docs/agents/agent.md`)

Panduan ini dibuat untuk **tim Backend & AI Coding Agent** agar dapat langsung melakukan setup lokal, memahami arsitektur, menjalankan migrasi database, serta melanjutkan pengembangan fitur tanpa konflik.

---

## 1. Langkah Setup Lokal (Manual & Otomatis)

### A. Prasyarat yang Harus Disiapkan Manual
1. **Python 3.13** (disarankan via `uv` atau installer resmi Python 3.13).
2. **PostgreSQL 16** (atau versi >= 15) berjalan di lokal (`127.0.0.1:5432`) atau instance Postgres tim.
3. **Buat Database Kosong di pgAdmin / `psql`**:
   ```sql
   CREATE DATABASE tendermate_be;
   ```
4. **Konfigurasi Environment (`.env`)**:
   Salin `.env.example` menjadi `.env`, lalu sesuaikan credential PostgreSQL dan secret JWT:
   ```powershell
   Copy-Item .env.example .env
   ```
   Isi minimal `.env`:
   ```env
   CP_APP_NAME="Construction Planning API"
   CP_CORS_ORIGINS='["http://localhost:3000","http://127.0.0.1:3000"]'
   CP_DATABASE_URL="postgresql+psycopg://postgres:<PASSWORD_ANDA>@127.0.0.1:5432/tendermate_be"
   CP_SECRET_KEY="<RANDOM_SECRET_MIN_32_CHARS>"
   CP_ACCESS_TOKEN_EXPIRE_MINUTES=480
   ```

### B. Setup Virtual Environment & Dependencies
```powershell
uv venv --python 3.13 .venv
uv pip install --python .\.venv\Scripts\python.exe -r requirements-dev.txt
```
*(Alternatif tanpa `uv`: `py -3.13 -m venv .venv` lalu `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`)*

### C. Jalankan Migrasi Database (Alembic)
```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

### D. Jalankan Server & Verifikasi
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
Cek endpoint:
- `GET http://127.0.0.1:8000/api/v1/health` → `{"status":"ok"}`
- `GET http://127.0.0.1:8000/api/v1/health/db` → `{"status":"ok","database":"connected"}`
- Swagger UI: `http://127.0.0.1:8000/docs`

### E. Periksa Kualitas Kode & Test (Wajib Sebelum Push / PR)
```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

---

## 2. Yang Sudah Tersedia vs yang Masih Harus Dikerjakan Manual/Lanjutan

### Sudah Tersedia di Repo Ini
- **Database Schema (31 tabel PostgreSQL + Alembic)** di `app/models/` (`users`, `organizations`, `projects`, `project_locations`, `geographic_profiles`, `materials`, `material_tests`, `material_requirements`, `suppliers`, `supplier_products`, `quotations`, `quotation_items`, `evaluations`, `recommendations`, `budgets`, `budget_items`, `purchase_orders`, `purchase_order_items`, `actual_transactions`, `deliveries`, `monitoring_rules`, `events`, `risk_alerts`, `agent_runs`, `agent_tasks`, `agent_actions`, `approvals`, `documents`, `data_sources`, `audit_logs`).
- **API Endpoints (PIC: Naufal Daffa — `FR-01` s.d. `FR-06`, `FR-09`, `FR-10`, `FR-12`, `FR-18`, `FR-20`, `FR-22`)**:
  - `app/api/auth.py`, `app/api/workspaces.py`, `app/api/projects.py`, `app/api/materials.py`, `app/api/budget.py`, `app/api/geo.py`, `app/api/catalog.py`, `app/api/evaluations.py`, `app/api/approvals.py`, `app/api/audit.py`, `app/api/reports.py`.
- **Dokumentasi API Frontend**: `docs/FRONTEND_API_GUIDE.md` + OpenAPI `/openapi.json`.

### Yang Masih Perlu Dikerjakan / Disiapkan Manual oleh Tim BE
1. **Modul API Lanjutan (PIC BE lain)**:
   - Supplier Directory, Quotation Upload/Extraction & Comparison (`FR-07`, `FR-08`, `FR-11`).
   - Monitoring Scheduler, Event Listener, & Risk Alert Inbox (`FR-13`, `FR-14`, `FR-15`).
   - AI Agent Orchestrator & LLM Integration (`FR-16`, `FR-17`, `FR-19`, `FR-21`).
2. **Integrasi Eksternal & Storage Nyata (Manual Config)**:
   - API Key LLM provider (disimpan di `.env`, **jangan** di-commit).
   - Object storage (S3/MinIO/R2) untuk file upload RAB & dokumen bukti PDF (saat ini dokumen menyimpan metadata & `storage_path`).
   - Provider Geo eksternal jika tidak memakai input manual.
3. **IDE Setup (VS Code)**:
   - Pilih interpreter `.venv\Scripts\python.exe` agar import `sqlalchemy`/`fastapi` tidak bergaris merah.

---

## 3. Aturan Kerja Agent & Developer
- **Branching**: jangan commit langsung ke `main` atau `develop`; buat branch `feat/<topik>` dari `develop` lalu buka PR ke `develop`.
- **Schema Changes**: setiap perubahan model di `app/models/` **wajib** diikuti `alembic revision --autogenerate -m "..."` dan `alembic upgrade head`.
- **Append-only Audit**: `audit_logs` tidak boleh diubah/dihapus via API.
- **No Auto-Payment**: `ActionClass.FINANCIAL_EXECUTION` wajib diblokir di MVP (`403 Forbidden`).
