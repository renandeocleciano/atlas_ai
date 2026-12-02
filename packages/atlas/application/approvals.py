"""Human-in-the-loop approval of remediation actions.

Guarantees:

* Nothing executes without an ``approved`` decision by a named human.
* Parameters are **re-verified at execution time** against current records with the same
  deterministic analysers that produced them. A refund whose amount exceeds the duplicate that
  can be proven now is refused, even if it was approved.
* Execution is at most once **per target**, not per approval. The operation ledger is keyed by what
  the action affects (for a refund, the duplicate payment IDs; see ``operation_key``). A double
  click or retried request returns the first result, and a second investigation of the same
  incident, approved separately, is refused instead of refunding the same payment again.
  (The insert-once ledger row is the guarantee; it holds under concurrent requests.)
* Every decision and execution is written to the audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from atlas.application.ports import IncidentDataReader
from atlas.domain.analysis.events import analyze_event_ordering
from atlas.domain.analysis.payments import analyze_payment_attempts
from atlas.domain.approvals import ApprovalStatus, approval_transition
from atlas.domain.report import ActionType
from atlas.shared.ids import new_id, stable_hash


@dataclass(frozen=True)
class ApprovalProposal:
    id: str
    investigation_id: str
    idempotency_key: str
    action_type: ActionType
    title: str
    rationale: str
    risk: str
    parameters: dict[str, Any]
    evidence_ids: list[str]


def proposals_from_report(investigation_id: str, report: dict[str, Any]) -> list[ApprovalProposal]:
    proposals = []
    for rec in report.get("recommendations", []):
        if not rec.get("requires_approval") or not rec.get("action_type"):
            continue
        key = stable_hash(
            investigation_id, rec["action_type"], repr(sorted(rec["parameters"].items()))
        )
        proposals.append(
            ApprovalProposal(
                id=new_id("apr"),
                investigation_id=investigation_id,
                idempotency_key=key,
                action_type=ActionType(rec["action_type"]),
                title=rec["title"],
                rationale=rec["rationale"],
                risk=rec["risk"],
                parameters=rec["parameters"],
                evidence_ids=rec["evidence_ids"],
            )
        )
    return proposals


def operation_key(action: ActionType, params: dict[str, Any]) -> str:
    """Identity of the side effect, independent of which investigation or approval proposed it.

    The amount is deliberately excluded for refunds: a second refund of the same payments is
    refused whatever its amount, which is conservative for money.
    """
    if action is ActionType.SIMULATED_REFUND:
        target = ",".join(sorted(str(x) for x in params.get("payment_ids", [])))
    elif action is ActionType.SIMULATED_STATE_RECONCILIATION:
        target = str(params.get("aggregate_id"))
    else:
        target = str(params.get("order_id"))
    return stable_hash("operation", action.value, target)


class ApprovalStore(Protocol):
    def get(self, approval_id: str) -> dict[str, Any] | None: ...

    def update_status(self, approval_id: str, status: ApprovalStatus, **fields: Any) -> None: ...

    def record_execution(
        self, approval: dict[str, Any], operation_key: str, result: dict[str, Any]
    ) -> tuple[str, dict[str, Any]]:
        """Insert once per ``operation_key``; return (owning approval ID, stored result)."""
        ...

    def audit(self, actor: str, action: str, subject_id: str, details: dict[str, Any]) -> None: ...

    def incident_id_for(self, investigation_id: str) -> str | None: ...


class ApprovalError(ValueError):
    pass


class ApprovalService:
    def __init__(self, store: ApprovalStore, reader: IncidentDataReader) -> None:
        self.store = store
        self.reader = reader

    def decide(
        self, approval_id: str, *, approver: str, approve: bool, note: str | None
    ) -> dict[str, Any]:
        if not approver.strip():
            raise ApprovalError("an approver identity is required")
        approval = self._get(approval_id)
        target = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        approval_transition(ApprovalStatus(approval["status"]), target)
        self.store.update_status(approval_id, target, decided_by=approver, decision_note=note)
        self.store.audit(
            approver,
            f"approval.{target.value}",
            approval_id,
            {"action_type": approval["action_type"], "note": note},
        )
        return self._get(approval_id)

    def execute(self, approval_id: str, *, actor: str) -> dict[str, Any]:
        approval = self._get(approval_id)
        status = ApprovalStatus(approval["status"])
        if status is ApprovalStatus.EXECUTED:
            return approval  # Idempotent repeat.
        approval_transition(status, ApprovalStatus.EXECUTED)  # Raises unless APPROVED.
        incident_id = self.store.incident_id_for(approval["investigation_id"])
        if incident_id is None:
            raise ApprovalError("investigation not found")
        problem = self._verify(
            incident_id, ActionType(approval["action_type"]), approval["parameters"]
        )
        if problem:
            result = {"status": "refused", "reason": problem, "simulated": True}
            self.store.update_status(
                approval_id, ApprovalStatus.EXECUTION_FAILED, execution_result=result
            )
            self.store.audit(actor, "approval.execution_refused", approval_id, result)
            return self._get(approval_id)
        action = ActionType(approval["action_type"])
        owner, result = self.store.record_execution(
            approval,
            operation_key(action, approval["parameters"]),
            {
                "status": "simulated_success",
                "simulated": True,
                "operation_id": new_id("simop"),
                "action_type": approval["action_type"],
                "parameters": approval["parameters"],
            },
        )
        if owner != approval_id:
            refused = {
                "status": "refused",
                "simulated": True,
                "reason": f"the same operation was already executed by approval {owner}",
                "operation_id": result.get("operation_id"),
            }
            self.store.update_status(
                approval_id, ApprovalStatus.EXECUTION_FAILED, execution_result=refused
            )
            self.store.audit(actor, "approval.execution_refused", approval_id, refused)
            return self._get(approval_id)
        self.store.update_status(approval_id, ApprovalStatus.EXECUTED, execution_result=result)
        self.store.audit(actor, "approval.executed", approval_id, result)
        return self._get(approval_id)

    def _get(self, approval_id: str) -> dict[str, Any]:
        approval = self.store.get(approval_id)
        if approval is None:
            raise KeyError(approval_id)
        return approval

    def _verify(self, incident_id: str, action: ActionType, params: dict[str, Any]) -> str | None:
        """Re-derive the justification from current records. Returns a problem or None."""
        if action is ActionType.SIMULATED_REFUND:
            attempts = self.reader.list_payment_attempts(
                incident_id, order_id=params.get("order_id")
            )
            duplicates = [
                o for o in analyze_payment_attempts(attempts) if o.code == "DUPLICATE_CAPTURE"
            ]
            if not duplicates:
                return "no duplicate capture is provable for this order in current records"
            details = duplicates[0].details
            if not set(params.get("payment_ids", [])) <= set(details["duplicate_payment_ids"]):
                return "refund targets a payment that is not a proven duplicate"
            if Decimal(str(params.get("amount", "0"))) > Decimal(details["excess_amount"]):
                return f"refund amount exceeds proven duplicate amount {details['excess_amount']}"
            return None
        if action is ActionType.SIMULATED_STATE_RECONCILIATION:
            aggregate_id = params.get("aggregate_id")
            events = self.reader.list_events(incident_id, aggregate_id=aggregate_id)
            snaps = [
                s
                for s in self.reader.list_state_snapshots(incident_id)
                if s.aggregate_id == aggregate_id
            ]
            observations = analyze_event_ordering(
                events,
                [
                    (s.aggregate_type, s.aggregate_id, s.observed_state, s.evidence_id)
                    for s in snaps
                ],
            )
            if not any(o.code == "STATE_DIVERGENCE" for o in observations):
                return "read model no longer diverges from the event stream"
            return None
        if action is ActionType.SIMULATED_TRANSACTION_REPLAY:
            return None if params.get("order_id") else "order_id is required"
        return f"unsupported action {action}"
