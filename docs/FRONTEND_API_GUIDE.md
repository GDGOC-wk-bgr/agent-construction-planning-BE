# TenderMate Backend API — Frontend Integration Guide (Stage 1)

Dokumentasi ini ditujukan untuk **Frontend Engineer & FE AI Agent** agar dapat langsung mengintegrasikan UI Next.js (sesuai desain Figma TenderMate) dengan API Backend FastAPI.

---

## 1. Base URL, Swagger & OpenAPI
- **Local Base URL**: `http://127.0.0.1:8000/api/v1`
- **Swagger UI (Interactive)**: `http://127.0.0.1:8000/docs`
- **OpenAPI JSON (Machine-readable untuk FE Agent)**: `http://127.0.0.1:8000/openapi.json`
- **Health Check**:
  - `GET /api/v1/health` → `{"status":"ok"}`
  - `GET /api/v1/health/db` → `{"status":"ok","database":"connected"}`

---

## 2. Authentication & Workspace Isolation (`FR-01`)
Semua endpoint selain `/health`, `/auth/register`, dan `/auth/login` wajib mengirim header:
```http
Authorization: Bearer <access_token>
```

| Method | Endpoint | Deskripsi |
|---|---|---|
| `POST` | `/auth/register` | Daftar akun (`email`, `full_name`, `password`, `persona`: `"HOMEOWNER"` \| `"CONTRACTOR"`). Mengembalikan `access_token` + `user`. |
| `POST` | `/auth/login` | Login (`email`, `password`). Mengembalikan `access_token` + `user`. |
| `GET` | `/auth/me` | Profil user aktif + daftar `workspaces` yang diikuti. |
| `PATCH` | `/auth/me` | Kirim hanya `full_name` (1–255 karakter). Mengembalikan user terbaru. |
| `POST` | `/auth/me/password` | Kirim `current_password` dan `new_password` (8–128 karakter). Ganti token lokal dengan `access_token` dari respons. Semua token lama akun ini kedaluwarsa. Kata sandi lama salah menghasilkan HTTP 400. |
| `POST` | `/workspaces` | Buat workspace organisasi kontraktor (`name`, `slug`). Pembuat otomatis menjadi `OWNER`. |
| `GET` | `/workspaces` | Daftar workspace milik user saat ini (terisolasi per keanggotaan). |
| `GET` | `/workspaces/{org_id}/members` | Daftar anggota workspace. |
| `POST` | `/workspaces/{org_id}/members` | Tambah anggota berdasarkan `email` + `role` (`OWNER`, `ADMIN`, `MEMBER`). |

Untuk rilis Pengaturan, jalankan `python -m alembic upgrade head` pada database aplikasi sebelum memulai API. Akun lama tetap bisa masuk.

---

## 3. Projects, Members & Summary (`FR-02`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `POST` | `/projects` | Buat proyek baru (pribadi atau `organization_id`), opsional `location` & `total_budget`. Otomatis membuat `budgets` awal. |
| `GET` | `/projects` | Daftar proyek yang dapat diakses user. Filter opsional: `?organization_id=...&status=ACTIVE`. |
| `GET` | `/projects/{project_id}` | Detail proyek + lokasi + `current_user_role`. |
| `PATCH` | `/projects/{project_id}` | Update profil atau transisi status (`DRAFT` → `ACTIVE` → `ON_HOLD` → `COMPLETED` → `ARCHIVED`). Hanya `OWNER` / `PROJECT_MANAGER`. |
| `GET` | `/projects/{project_id}/summary` | Ringkasan KPI untuk Dashboard (`02 Home` & `05 Project Overview`): `baseline_amount`, `committed_amount`, `actual_amount`, `remaining_budget`, `forecast_amount`, `variance_amount`, `material_requirements_count`, `open_risk_alerts_count`, `pending_approvals_count`. |
| `GET` | `/projects/{project_id}/members` | Daftar anggota proyek. |
| `POST` | `/projects/{project_id}/members` | Tambah/ubah role anggota (`OWNER`, `PROJECT_MANAGER`, `PROCUREMENT_STAFF`, `VIEWER`). |
| `DELETE` | `/projects/{project_id}/members/{user_id}` | Hapus anggota proyek (tidak bisa menghapus owner). |

> **Catatan RBAC**: Role `VIEWER` hanya memiliki akses baca (`GET`). Semua aksi tulis (`POST`/`PATCH`/`DELETE`) akan mengembalikan `403 Forbidden`.

---

## 4. Material Requirements & RAB Import (`FR-04`, `FR-05`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `GET` | `/projects/{project_id}/materials` | Daftar kebutuhan material (sudah termasuk `total_estimate = quantity * estimated_unit_price`). |
| `POST` | `/projects/{project_id}/materials` | Tambah kebutuhan material manual. Jika `link_to_budget: true` dan `estimated_unit_price` diisi, `BudgetItem` otomatis disinkronkan. |
| `PATCH` | `/projects/{project_id}/materials/{requirement_id}` | Update kebutuhan material (`data_version` otomatis bertambah +1). |
| `DELETE` | `/projects/{project_id}/materials/{requirement_id}` | Hapus kebutuhan material. |
| `POST` | `/projects/{project_id}/rab/preview` | Validasi baris RAB (JSON `{rows, column_mapping}`) **tanpa menyimpan ke DB**. Mengembalikan `valid_rows` dan `errors` per baris (`row_number`, `field`, `message`). |
| `POST` | `/projects/{project_id}/rab/preview-csv` | Upload file CSV (`multipart/form-data`: `file` + opsional `column_mapping_json`). Mendukung alias kolom Indonesia (`nama`, `kategori`, `jumlah`, `satuan`, `harga_satuan`, `spesifikasi`, `tenggat`, `bukti`). |
| `POST` | `/projects/{project_id}/rab/confirm` | Simpan `rows` tervalidasi secara atomik. Wajib mengirim `import_batch_key` unik; konfirmasi ulang dengan key sama tidak akan menggandakan data (`skipped_duplicate: true`). |

---

## 5. Budget & Purchase Reconciliation (`FR-12`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `GET` | `/projects/{project_id}/budget` | Ringkasan anggaran proyek + rincian per `BudgetItem` (`baseline_amount`, `committed_amount`, `actual_amount`, `remaining_amount`, `variance_amount`). |
| `POST` | `/projects/{project_id}/budget/items` | Tambah pos anggaran baru dan hitung ulang `total_baseline`. |
| `GET` | `/projects/{project_id}/transactions` | Daftar transaksi komitmen & pembelian aktual. |
| `POST` | `/projects/{project_id}/transactions` | Catat transaksi `COMMITTED`, `ACTUAL`, atau `ADJUSTMENT` dengan `idempotency_key` unik. Jika `transaction_type: "ACTUAL"` dan `convert_from_committed: true`, nominal dipindahkan dari `committed_amount` ke `actual_amount` dalam transaksi PostgreSQL tanpa hitung ganda. |

---

## 6. Geo Profile (`FR-03`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `GET` | `/projects/{project_id}/geo` | Lokasi, profil geografis terbaru, dan `missing_attributes` (atribut kosong tidak pernah dikarang). |
| `PUT` | `/projects/{project_id}/geo/location` | Simpan/koreksi manual alamat & koordinat (`latitude`, `longitude`, `source`). |
| `POST` | `/projects/{project_id}/geo/profile` | Simpan atau override manual atribut iklim/lingkungan (`attributes`, `provider`, `trust_label`, `confidence`). |

---

## 7. Material Catalog, Tests & Documents (`FR-06`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `GET` | `/materials/catalog` | Cari katalog material (`?category=&q=`) beserta daftar `tests` dan `missing_critical_fields`. |
| `POST` | `/materials/catalog` | Tambah material katalog (`name`, `category`, `unit`, `specifications`, `standards`, `source_ref`). |
| `GET` | `/materials/catalog/{material_id}` | Detail material + riwayat uji + data kritis yang masih kurang. |
| `POST` | `/materials/catalog/{material_id}/tests` | Tambah hasil uji teknis & tautan `evidence_document_id`. |
| `POST` | `/projects/{project_id}/documents` | Registrasi metadata dokumen bukti (`sha256`, `trust_label`, `source_ref`). |
| `GET` | `/projects/{project_id}/documents` | Daftar dokumen bukti proyek. |

---

## 8. Technical Eligibility & Recommendations (`FR-09`, `FR-10`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `POST` | `/projects/{project_id}/evaluations/run` | Jalankan *eligibility gate* teknis lebih dulu, lalu hitung skor berbobot awal (**35% Mutu, 25% Lokasi, 20% Biaya, 10% Ketersediaan, 10% Garansi**) hanya untuk kandidat layak. Rekomendasi lama ditandai `SUPERSEDED`. |
| `GET` | `/projects/{project_id}/recommendations` | Daftar rekomendasi + rincian skor + `unknown_fields` + riwayat versi. |
| `POST` | `/projects/{project_id}/recommendations/{recommendation_id}/decision` | Terima (`ACCEPTED`) atau tolak (`REJECTED`) rekomendasi (`OWNER` / `PROJECT_MANAGER`). |

---

## 9. Human Approvals, Audit Logs & Report Export (`FR-18`, `FR-20`, `FR-22`)
| Method | Endpoint | Deskripsi |
|---|---|---|
| `POST` | `/projects/{project_id}/approvals/requests` | Buat permintaan persetujuan terikat pada `action_payload_hash`, `data_version`, dan `expires_at`. `FINANCIAL_EXECUTION` otomatis ditolak (`403`). |
| `GET` | `/projects/{project_id}/approvals` | Daftar antrean persetujuan (filter `?status=PENDING`). |
| `POST` | `/projects/{project_id}/approvals/{approval_id}/decision` | Putuskan `APPROVED` / `REJECTED` / `CANCELLED`. Memvalidasi role, kedaluwarsa, `current_data_version`, dan mencegah eksekusi ganda (`409`). |
| `GET` | `/projects/{project_id}/audit-logs` | Log aktivitas *append-only* (pelaku, pemicu, versi input, alat, persetujuan, hasil). |
| `GET` | `/projects/{project_id}/reports/export` | Ekspor laporan proyek (`?format=json\|csv\|markdown`) lengkap dengan tanggal, sumber, dan rujukan bukti. |

---

## 10. Enum & Trust Model Standar (dari PRD)
- **`ProjectStatus`**: `DRAFT`, `ACTIVE`, `ON_HOLD`, `COMPLETED`, `ARCHIVED`
- **`ProjectRole`**: `OWNER`, `PROJECT_MANAGER`, `PROCUREMENT_STAFF`, `VIEWER`
- **`TrustLabel`**: `VERIFIED`, `SUPPLIER_CLAIM`, `USER_PROVIDED`, `ESTIMATED`, `UNKNOWN`, `STALE`
- **`TransactionType`**: `COMMITTED`, `ACTUAL`, `ADJUSTMENT`
- **Format Error Standar FastAPI**:
  ```json
  { "detail": "Human-readable error message" }
  ```
  - `401` Token tidak ada / tidak valid / kedaluwarsa
  - `403` Role atau keanggotaan workspace/proyek tidak diizinkan
  - `404` Resource tidak ditemukan
  - `409` Konflik (email/slug sudah terdaftar, transisi status tidak valid)
  - `422` Validasi input gagal
