from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

_FIELD_LABELS: dict[str, str] = {
    "name": "Nama",
    "project_type": "Tipe proyek",
    "total_budget": "Total anggaran",
    "start_date": "Tanggal mulai",
    "target_end_date": "Tanggal selesai",
    "latitude": "Lintang (latitude)",
    "longitude": "Bujur (longitude)",
    "address": "Alamat",
    "quantity": "Jumlah",
    "unit": "Satuan",
    "estimated_unit_price": "Harga satuan estimasi",
    "baseline_amount": "Nominal anggaran",
    "amount": "Nominal",
    "email": "Email",
    "password": "Kata sandi",
    "full_name": "Nama lengkap",
    "category": "Kategori",
    "categories": "Kategori",
    "coverage_areas": "Area layanan",
    "unit_price": "Harga satuan",
    "delivery_cost": "Ongkos kirim",
    "additional_cost": "Biaya tambahan",
    "offered_quantity": "Jumlah penawaran",
    "tax_rate_pct": "Tarif pajak (%)",
    "reason": "Alasan",
}


def _translate_error(err: dict[str, Any]) -> tuple[str, str]:
    loc = [str(part) for part in err.get("loc", ()) if part not in ("body", "query", "path")]
    field = ".".join(loc) if loc else "input"
    leaf = loc[-1] if loc else "input"
    label = _FIELD_LABELS.get(leaf, leaf)
    err_type = str(err.get("type", ""))
    ctx = err.get("ctx") or {}

    if err_type == "missing":
        return field, f"{label} wajib diisi."
    if err_type == "string_too_short":
        min_len = ctx.get("min_length", 1)
        return field, f"{label} minimal {min_len} karakter."
    if err_type == "string_too_long":
        max_len = ctx.get("max_length", "")
        return field, f"{label} maksimal {max_len} karakter."
    if err_type == "greater_than":
        gt = ctx.get("gt", 0)
        return field, f"{label} harus lebih dari {gt}."
    if err_type == "greater_than_equal":
        ge = ctx.get("ge", 0)
        return field, f"{label} tidak boleh kurang dari {ge}."
    if err_type == "less_than_equal":
        le = ctx.get("le", "")
        return field, f"{label} tidak boleh lebih dari {le}."
    if err_type in ("int_parsing", "float_parsing", "decimal_parsing"):
        return field, f"{label} harus berupa angka yang valid."
    if err_type == "date_from_datetime_parsing":
        return field, f"{label} harus berupa tanggal valid (YYYY-MM-DD)."
    if err_type == "enum":
        expected = ctx.get("expected", "")
        return field, f"{label} harus salah satu dari: {expected}."
    if err_type == "json_invalid":
        return field, "Format JSON permintaan tidak valid."
    if err_type == "value_error":
        raw_msg = str(err.get("msg", "")).removeprefix("Value error, ").strip()
        return field, raw_msg or f"{label} tidak valid."

    raw_msg = str(err.get("msg", "Input tidak valid."))
    return field, f"{label}: {raw_msg}"


async def validation_exception_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return Indonesian field-level validation messages for HTTP 422 responses."""
    formatted_errors: list[dict[str, str]] = []
    for err in exc.errors():
        field, message = _translate_error(err)
        formatted_errors.append(
            {
                "field": field,
                "message": message,
                "type": str(err.get("type", "validation_error")),
            }
        )

    summary = (
        formatted_errors[0]["message"]
        if len(formatted_errors) == 1
        else "; ".join(item["message"] for item in formatted_errors)
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content={
            "detail": summary,
            "errors": formatted_errors,
        },
    )
