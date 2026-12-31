"""Typed synthetic inputs and investigation records."""

from datetime import date, datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def new_id() -> str:
    return uuid4().hex


def now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(StrictModel):
    model_config = ConfigDict(frozen=True)
    id: str


class Supplier(Source):
    kind: Literal["supplier"] = "supplier"
    name: str
    ownership_group: str
    registered_domain: str
    master_contact: str
    master_account: str


class Invoice(Source):
    kind: Literal["invoice"] = "invoice"
    supplier_id: str
    number: str
    issued: date
    due: date
    amount_minor: int = Field(gt=0)
    currency: Literal["USD"] = "USD"
    description: str
    claimed_account: str


class Transaction(Source):
    kind: Literal["transaction"] = "transaction"
    supplier_id: str
    paid_on: date
    amount_minor: int = Field(gt=0)
    currency: Literal["USD"] = "USD"
    account: str
    reference: str


class Communication(Source):
    kind: Literal["communication"] = "communication"
    invoice_id: str
    received_at: datetime
    sender_domain: str
    reply_to_domain: str
    text: str


class ChangeRecord(Source):
    kind: Literal["change_record"] = "change_record"
    invoice_id: str
    decision: Literal["approved", "denied", "unknown"]
    registry_reference: str


class Arrangement(Source):
    kind: Literal["arrangement"] = "arrangement"
    account: str
    status: Literal["approved", "not_found", "unavailable"]
    supplier_ids: tuple[str, ...] = ()
    registry_reference: str | None = None


SourceRecord = Annotated[
    Supplier | Invoice | Transaction | Communication | ChangeRecord | Arrangement, Field(discriminator="kind")
]
ScenarioId = Literal["coordinated", "legitimate", "inconclusive"]


class Scenario(Source):
    id: ScenarioId
    title: str
    synthetic: Literal[True] = True
    anchor_invoice_id: str
    records: tuple[SourceRecord, ...]


class ScenarioInfo(StrictModel):
    id: ScenarioId
    title: str
    synthetic: Literal[True] = True


class Evidence(StrictModel):
    id: str = Field(default_factory=new_id)
    recorded_at: datetime = Field(default_factory=now)
    source: SourceRecord


FindingCode = Literal[
    "shared_beneficiary", "historical_account_mismatch", "duplicate_invoice",
    "unauthorized_beneficiary_change", "communication_discrepancy",
    "documented_shared_arrangement", "potential_coordination", "verification_required",
]
Basis = Literal["observed", "inferred"]


class Finding(StrictModel):
    id: str = Field(default_factory=new_id)
    recorded_at: datetime = Field(default_factory=now)
    code: FindingCode
    basis: Basis
    description: str
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class GraphNode(StrictModel):
    id: str
    kind: Literal["supplier", "invoice", "account", "transaction", "communication", "change_record", "arrangement"]
    label: str


class Relationship(StrictModel):
    id: str
    source: str
    target: str
    relation: str
    basis: Basis
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class Graph(StrictModel):
    nodes: list[GraphNode]
    edges: list[Relationship]


class ToolEvent(StrictModel):
    id: str = Field(default_factory=new_id)
    step: int
    occurred_at: datetime = Field(default_factory=now)
    tool: str
    outcome: Literal["ok", "rejected"]
    evidence_ids: tuple[str, ...] = ()


class ValidationIssue(StrictModel):
    field: Literal["arguments", "code", "evidence_ids", "supplier_id", "invoice_id", "account"]
    issue: Literal["required", "unexpected_field", "unsupported_classification", "invalid_evidence_id_format",
                   "expected_evidence_array", "invalid_evidence_count", "invalid_format"]


class ToolDiagnostic(StrictModel):
    code: Literal["tool_not_allowed", "malformed_json", "invalid_arguments", "record_out_of_scope",
                  "account_out_of_scope", "arguments_mismatch", "duplicate_evidence_ids", "unknown_evidence_ids",
                  "checks_incomplete", "unsupported_classification", "evidence_set_mismatch",
                  "verification_not_supported", "verification_finding_required", "verification_evidence_mismatch",
                  "supplier_record_required", "supplier_not_linked", "duplicate_invalid_call", "duplicate_call"]
    issues: tuple[ValidationIssue, ...] = ()


EventKind = Literal[
    "investigation_started", "model_request_started", "model_request_completed", "tool_selected",
    "tool_execution_started", "tool_execution_completed", "evidence_discovered", "relationship_discovered",
    "finding_validated", "verification_task_created", "investigation_completed", "investigation_failed",
    "investigation_stopped",
]
StopReason = Literal[
    "workflow_complete", "driver_finished", "step_limit", "turn_limit", "tool_call_limit", "model_call_limit",
    "timeout", "driver_error", "rate_limited", "provider_timeout", "provider_unavailable", "provider_auth",
    "model_unavailable", "provider_rejected", "invalid_response", "provider_refusal", "output_limit",
    "cancelled", "interrupted", "collection_budget", "validation_correction_limit", "public_demo_budget",
]
ExecutionMode = Literal["deterministic", "live_ai", "model"]


class RunEvent(StrictModel):
    sequence: int = Field(ge=1)
    kind: EventKind
    occurred_at: datetime = Field(default_factory=now)
    status: Literal["started", "ok", "rejected", "duplicate", "failed", "stopped"]
    tool: str | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    arguments: dict[str, str] = Field(default_factory=dict)
    evidence_ids: tuple[str, ...] = ()
    object_id: str | None = None
    summary: str | None = None
    reason: StopReason | None = None
    attempt: int | None = Field(default=None, ge=1)
    validation: ToolDiagnostic | None = None


InvestigationStatus = Literal["running", "completed", "needs_review", "reviewed", "incomplete"]
Disposition = Literal["potential_coordination", "documented_arrangement", "inconclusive"]


class AgentRun(StrictModel):
    id: str = Field(default_factory=new_id)
    mode: ExecutionMode
    started_at: datetime = Field(default_factory=now)
    finished_at: datetime | None = None
    deadline_at: datetime | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    provider: str | None = None
    model: str | None = None
    stop_reason: StopReason | None = None
    decisions: int = 0
    model_requests: int = 0
    model_responses: int = 0
    tool_attempts: int = 0
    steps: int = 0
    events: list[ToolEvent] = Field(default_factory=list)
    timeline: list[RunEvent] = Field(default_factory=list)


Outcome = Literal["confirmed", "contradicted", "inconclusive"]


class ReviewerOutcome(StrictModel):
    outcome: Outcome
    reviewer_id: str
    recorded_at: datetime = Field(default_factory=now)
    simulated: Literal[True] = True


class VerificationTask(StrictModel):
    id: str = Field(default_factory=new_id)
    created_at: datetime = Field(default_factory=now)
    supplier_id: str
    contact_on_file: str
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    status: Literal["pending", "reviewed"] = "pending"
    review: ReviewerOutcome | None = None
    simulated: Literal[True] = True


class CaseStatus(StrictModel):
    id: str = Field(default_factory=new_id)
    scenario: ScenarioId
    created_at: datetime = Field(default_factory=now)
    status: InvestigationStatus = "running"
    disposition: Disposition | None = None
    summary: str | None = None
    run: AgentRun


class Investigation(CaseStatus):
    evidence: list[Evidence] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    tasks: list[VerificationTask] = Field(default_factory=list)
    graph: Graph = Field(default_factory=lambda: Graph(nodes=[], edges=[]))

    @model_validator(mode="after")
    def validate_references(self):
        ids = {entry.id for entry in self.evidence}
        if len(ids) != len(self.evidence):
            raise ValueError("duplicate evidence IDs")
        for entry in (*self.findings, *self.tasks, *self.graph.edges, *self.run.events, *self.run.timeline):
            refs = entry.evidence_ids
            if len(set(refs)) != len(refs) or not set(refs) <= ids:
                raise ValueError("invalid case evidence references")
        nodes = {node.id for node in self.graph.nodes}
        if any(edge.source not in nodes or edge.target not in nodes for edge in self.graph.edges):
            raise ValueError("invalid graph endpoint")
        return self


class CaseEvidence(StrictModel):
    evidence: list[Evidence]
    findings: list[Finding]
