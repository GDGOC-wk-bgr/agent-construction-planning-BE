import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class LlmResult:
    """Result from an OpenAI-compatible chat completion request."""

    content: str | None
    model: str
    latency_ms: float
    used_fallback: bool
    error: str | None = None


class LlmClient:
    """Thin OpenAI-compatible LLM adapter with graceful fallback (NFR-12)."""

    def __init__(self, settings: Settings | None = None) -> None:
        config = settings or Settings()
        self.base_url = config.llm_base_url.rstrip("/")
        self.api_key = config.llm_api_key.strip()
        self.model = config.llm_model.strip() or "auto"
        self.timeout_seconds = config.llm_timeout_seconds

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    def complete_chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 350,
    ) -> LlmResult:
        if not self.is_configured:
            return LlmResult(
                content=None,
                model=self.model,
                latency_ms=0.0,
                used_fallback=True,
                error="LLM API key is not configured.",
            )

        payload = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "TenderMate-BE/0.1",
            },
            method="POST",
        )
        start = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            content = body["choices"][0]["message"]["content"]
            model_used = str(body.get("model") or self.model)
            return LlmResult(
                content=content,
                model=model_used,
                latency_ms=latency_ms,
                used_fallback=False,
            )
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return LlmResult(
                content=None,
                model=self.model,
                latency_ms=latency_ms,
                used_fallback=True,
                error=f"{type(exc).__name__}: {exc}",
            )

    def summarize_investigation(
        self,
        *,
        material_name: str,
        quantity: str,
        old_unit_price: str,
        new_unit_price: str,
        price_delta_per_unit: str,
        total_cost_impact: str,
        budget_impact_pct: float | None,
        source_ref: str,
    ) -> LlmResult:
        """Draft a concise Indonesian procurement summary without recalculating math."""
        system_prompt = (
            "Kamu adalah asisten pengadaan konstruksi TenderMate. "
            "Jawab singkat, terstruktur, dan jelas dalam bahasa Indonesia. "
            "Gunakan HANYA angka yang diberikan backend; jangan mengarang harga, stok, "
            "atau standar teknis."
        )
        pct_line = (
            f"Dampak terhadap baseline anggaran: {budget_impact_pct:.2f}%.\n"
            if budget_impact_pct is not None
            else "Baseline anggaran belum tersedia.\n"
        )
        user_prompt = (
            f"Material: {material_name}\n"
            f"Jumlah: {quantity}\n"
            f"Harga lama/satuan: Rp{old_unit_price}\n"
            f"Harga baru/satuan: Rp{new_unit_price}\n"
            f"Selisih/satuan (server): Rp{price_delta_per_unit}\n"
            f"Total dampak biaya (server): Rp{total_cost_impact}\n"
            f"{pct_line}"
            f"Sumber: {source_ref}\n\n"
            "Berikan: (1) ringkasan dampak, (2) 2 langkah tindak lanjut non-binding "
            "sebelum persetujuan manusia."
        )
        return self.complete_chat(system_prompt=system_prompt, user_prompt=user_prompt)
