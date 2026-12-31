from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from app.repositories.monitoring import MonitoringRepository
from app.schemas.agent import (
    ActionStatus,
    ActionVerificationRecord,
    ActionVerifyRequest,
    AgentRunRecord,
    AgentRunStatus,
    InvestigationRequest,
    ProposedAction,
    ToolExecutionRecord,
    ToolExecutionRequest,
    VerificationStatus,
)
from app.schemas.common import UserRole, can_manage_suppliers
from app.schemas.monitoring import RiskAlertStatus

# Strict MVP allowlist (BR-09). Financial execution / binding commitments are excluded.
ALLOWED_TOOLS: dict[str, dict[str, object]] = {
    "calculate_price_impact": {
        "binding": False,
        "expected_outcome": "price_impact_calculated",
    },
    "create_draft_rfq": {
        "binding": False,
        "expected_outcome": "draft_rfq_created",
    },
    "create_draft_po": {
        "binding": False,
        "expected_outcome": "draft_po_created",
    },
    "create_comparison_report": {
        "binding": False,
        "expected_outcome": "comparison_report_created",
    },
    "send_in_app_notification": {
        "binding": False,
        "expected_outcome": "notification_dispatched",
    },
}


class AgentNotFoundError(LookupError):
    """Raised when an agent action record does not exist."""


class AgentPermissionError(PermissionError):
    """Raised when a role lacks permission or a tool is not allowlisted."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


class AgentService:
    """Single Agent Orchestrator for FR-16, FR-17, and FR-19."""

    def __init__(self, monitoring_repository: MonitoringRepository | None = None) -> None:
        self._lock = Lock()
        self._monitoring_repository = monitoring_repository
        self._runs: dict[str, AgentRunRecord] = {}
        self._actions: dict[str, ToolExecutionRecord] = {}
        self._idempotency_index: dict[str, str] = {}

    def _require_write_access(self, role: UserRole) -> None:
        if not can_manage_suppliers(role):
            raise AgentPermissionError("Viewer role cannot run or execute agent actions.")

    def investigate_and_plan(
        self,
        payload: InvestigationRequest,
        *,
        role: UserRole,
    ) -> AgentRunRecord:
        self._require_write_access(role)
        now = _utcnow()
        price_delta = round(payload.new_unit_price - payload.old_unit_price, 2)
        total_impact = round(payload.quantity * price_delta, 2)
        budget_impact_pct = (
            round((total_impact / payload.budget_baseline) * 100.0, 2)
            if payload.budget_baseline is not None
            else None
        )

        findings = [
            f"Perubahan harga {payload.material_name}: "
            f"{payload.quantity:g} × Rp{price_delta:,.0f} = Rp{total_impact:,.0f}."
        ]
        if budget_impact_pct is not None:
            findings.append(
                f"Dampak terhadap baseline anggaran (Rp{payload.budget_baseline:,.0f}): "
                f"{budget_impact_pct:.2f}%."
            )

        proposed_actions = [
            ProposedAction(
                step=1,
                tool_name="create_comparison_report",
                description="Susun perbandingan pemasok alternatif yang memenuhi syarat teknis.",
                requires_approval=False,
                binding=False,
            ),
            ProposedAction(
                step=2,
                tool_name="create_draft_rfq",
                description="Siapkan draf RFQ untuk meminta penawaran ulang (tidak mengikat).",
                requires_approval=False,
                binding=False,
            ),
            ProposedAction(
                step=3,
                tool_name="issue_purchase_order",
                description="Penerbitan PO / komitmen pembelian memerlukan persetujuan manusia.",
                requires_approval=True,
                binding=True,
            ),
        ]

        record = AgentRunRecord(
            id=f"agrun-{uuid4().hex[:10]}",
            project_id=payload.project_id,
            alert_id=payload.alert_id,
            status=AgentRunStatus.WAITING_APPROVAL,
            material_name=payload.material_name,
            quantity=payload.quantity,
            old_unit_price=payload.old_unit_price,
            new_unit_price=payload.new_unit_price,
            price_delta_per_unit=price_delta,
            total_cost_impact=total_impact,
            budget_impact_pct=budget_impact_pct,
            findings=findings,
            evidence_references=[payload.source_reference],
            assumptions=[
                "Perhitungan dilakukan deterministik di backend berdasarkan kuantitas yang diberikan.",
                "Belum mencakup ongkir atau biaya tambahan yang belum diketahui.",
            ],
            uncertainties=[
                "Ketersediaan stok terkini dan tanggal kirim pasti memerlukan konfirmasi pemasok."
            ],
            proposed_actions=proposed_actions,
            auto_executed=False,
            created_at=now,
        )
        with self._lock:
            self._runs[record.id] = record.model_copy(deep=True)
        return record

    def list_runs(self, *, project_id: str | None = None) -> list[AgentRunRecord]:
        with self._lock:
            return [
                r.model_copy(deep=True)
                for r in self._runs.values()
                if project_id is None or r.project_id == project_id
            ]

    def execute_tool(
        self,
        payload: ToolExecutionRequest,
        *,
        role: UserRole,
    ) -> ToolExecutionRecord:
        self._require_write_access(role)
        # BR-08: idempotency check prevents duplicate side effects.
        with self._lock:
            existing_id = self._idempotency_index.get(payload.idempotency_key)
            if existing_id is not None:
                return self._actions[existing_id].model_copy(deep=True)

        # BR-09: strictly enforce allowlist.
        tool_meta = ALLOWED_TOOLS.get(payload.tool_name)
        if tool_meta is None:
            raise AgentPermissionError(
                f"Tool '{payload.tool_name}' is not in the MVP allowlist and was rejected."
            )

        now = _utcnow()
        is_draft_tool = payload.tool_name.startswith("create_draft_")
        output: dict[str, object] = {
            "tool": payload.tool_name,
            "project_id": payload.project_id,
            "binding": False,
            "summary": (
                f"Draf dibuat dari alat '{payload.tool_name}' (tidak mengikat)."
                if is_draft_tool
                else f"Alat '{payload.tool_name}' dijalankan."
            ),
            "data": payload.payload,
        }
        record = ToolExecutionRecord(
            id=f"act-{uuid4().hex[:10]}",
            tool_name=payload.tool_name,
            project_id=payload.project_id,
            alert_id=payload.alert_id,
            idempotency_key=payload.idempotency_key,
            action_status=ActionStatus.DRAFT if is_draft_tool else ActionStatus.EXECUTED,
            verification_status=VerificationStatus.PENDING_VERIFICATION,
            binding=False,
            expected_outcome=str(tool_meta["expected_outcome"]),
            output=output,
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._actions[record.id] = record.model_copy(deep=True)
            self._idempotency_index[payload.idempotency_key] = record.id
        return record

    def list_actions(self, *, project_id: str | None = None) -> list[ToolExecutionRecord]:
        with self._lock:
            return [
                a.model_copy(deep=True)
                for a in self._actions.values()
                if project_id is None or a.project_id == project_id
            ]

    def verify_action(
        self,
        action_id: str,
        payload: ActionVerifyRequest,
        *,
        role: UserRole,
    ) -> ActionVerificationRecord:
        self._require_write_access(role)
        with self._lock:
            action = self._actions.get(action_id)
            if action is None:
                raise AgentNotFoundError(f"Action '{action_id}' not found.")

        now = _utcnow()
        evidence = (payload.observed_evidence or "").strip()
        observed = (payload.observed_outcome or "").strip()
        expected = payload.expected_outcome.strip()

        if not evidence or not observed:
            # FR-19 / PRD §4.8: without observable evidence, NEVER mark VERIFIED.
            updated = action.model_copy(
                update={
                    "action_status": ActionStatus.EXECUTED,
                    "verification_status": VerificationStatus.PENDING_VERIFICATION,
                    "risk_resolved": False,
                    "monitoring_resumed": False,
                    "updated_at": now,
                }
            )
            msg = "Bukti hasil belum tersedia; status dipertahankan menunggu verifikasi."
        elif observed != expected:
            updated = action.model_copy(
                update={
                    "action_status": ActionStatus.FAILED,
                    "verification_status": VerificationStatus.MISMATCH,
                    "risk_resolved": False,
                    "monitoring_resumed": False,
                    "error": f"Hasil aktual '{observed}' tidak cocok dengan harapan '{expected}'.",
                    "updated_at": now,
                }
            )
            msg = "Bukti berbeda dari hasil yang diharapkan; risiko belum ditutup."
        else:
            updated = action.model_copy(
                update={
                    "action_status": ActionStatus.VERIFIED,
                    "verification_status": VerificationStatus.VERIFIED,
                    "risk_resolved": True,
                    "monitoring_resumed": True,
                    "error": None,
                    "updated_at": now,
                }
            )
            if updated.alert_id and self._monitoring_repository is not None:
                alert = self._monitoring_repository.get_alert(updated.alert_id)
                if alert is not None:
                    self._monitoring_repository.save_alert(
                        alert.model_copy(
                            update={"status": RiskAlertStatus.RESOLVED, "updated_at": now}
                        )
                    )
            msg = "Hasil aktual cocok dengan bukti; risiko ditutup dan pemantauan dilanjutkan."

        with self._lock:
            self._actions[action_id] = updated.model_copy(deep=True)

        return ActionVerificationRecord(
            action_id=updated.id,
            alert_id=updated.alert_id,
            action_status=updated.action_status,
            verification_status=updated.verification_status,
            risk_resolved=updated.risk_resolved,
            monitoring_resumed=updated.monitoring_resumed,
            message=msg,
            verified_at=now,
        )
