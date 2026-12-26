"""Allowlisted tools bound to one synthetic data set and its active case."""

from dataclasses import dataclass, field
import json
from typing import Annotated, TypeVar

from pydantic import Field, StringConstraints, ValidationError

from .llm.base import ToolCall
from .normalization import invoice_key
from .correlation import Rejected, candidates, evidence_refs, verification_candidate
from .models import (
    Arrangement, ChangeRecord, Communication, Evidence, Finding, FindingCode, Investigation, Invoice, Scenario,
    SourceRecord, StrictModel, Supplier, ToolDiagnostic, Transaction, ValidationIssue, VerificationTask,
)

SourceId = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]
EvidenceId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
References = Annotated[list[EvidenceId], Field(min_length=1, max_length=24, description=(
    "Exact array of unique case evidence IDs from the current tool action. Each is 32 lowercase hexadecimal characters. "
    "Never use source record IDs, abbreviations, or placeholders."))]
RecordT = TypeVar("RecordT", Invoice, Supplier)


class InvoiceArgs(StrictModel):
    invoice_id: SourceId


class SupplierArgs(StrictModel):
    supplier_id: SourceId


class AccountArgs(StrictModel):
    account: SourceId


class FindingArgs(StrictModel):
    code: FindingCode = Field(description="Copy the classification from a current supported finding, for example shared_beneficiary.")
    evidence_ids: References


class VerificationArgs(SupplierArgs):
    supplier_id: SourceId = Field(description="Exact supplier record ID from the current verification action, for example A-S1.")
    evidence_ids: References


TOOL_SPECS = {
    "get_invoice": (InvoiceArgs, "Read one invoice from the active synthetic scenario."),
    "get_supplier": (SupplierArgs, "Read a supplier master record in the active scenario."),
    "find_related_invoices": (InvoiceArgs, "Find potential duplicates for the invoice's supplier."),
    "find_shared_accounts": (AccountArgs, "Find invoices in the active scenario claiming this beneficiary token."),
    "get_transaction_history": (SupplierArgs, "Read prior synthetic transactions for this supplier."),
    "inspect_communication": (InvoiceArgs, "Read invoice communications and separate synthetic change-log records."),
    "check_shared_arrangement": (AccountArgs, "Read the independent synthetic registry record for the token."),
    "record_finding": (FindingArgs, "Copy the action's arguments exactly. Required: code and evidence_ids only. "
                       "Use a separate call per classification. The server sets basis and description."),
    "create_verification_task": (VerificationArgs, "Copy the unlocked verification action's arguments exactly. "
                                 "Required: supplier_id and evidence_ids only. The server selects the contact on file."),
}


class ToolRejected(Rejected):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.diagnostic = ToolDiagnostic(code=code)


def _argument_diagnostic(call: ToolCall, error: ValidationError) -> ToolDiagnostic:
    if isinstance(call.input, dict) and set(call.input) == {"_unparseable_arguments"}:
        return ToolDiagnostic(code="malformed_json")
    issues = []
    for entry in error.errors(include_url=False, include_context=False, include_input=False):
        kind, location = entry["type"], entry["loc"]
        field = location[0] if location and location[0] in {"code", "evidence_ids", "supplier_id", "invoice_id", "account"} else "arguments"
        if kind == "missing":
            issue = "required"
        elif kind == "extra_forbidden":
            field, issue = "arguments", "unexpected_field"
        elif field == "code":
            issue = "unsupported_classification"
        elif field == "evidence_ids":
            if len(location) > 1:
                issue = "invalid_evidence_id_format"
            else:
                issue = "invalid_evidence_count" if kind in ("too_short", "too_long") else "expected_evidence_array"
        else:
            issue = "invalid_format"
        item = ValidationIssue(field=field, issue=issue)
        if item not in issues:
            issues.append(item)
    return ToolDiagnostic(code="invalid_arguments", issues=tuple(issues))


WRITE_TOOLS = {"record_finding", "create_verification_task"}


def tool_schemas(*, evidence_aliases: bool = False) -> list[dict]:
    specs = []
    for name, (schema, description) in TOOL_SPECS.items():
        parameters = schema.model_json_schema()
        if evidence_aliases and name in WRITE_TOOLS:
            references = parameters["properties"]["evidence_ids"]
            references["items"]["pattern"] = r"^([0-9a-f]{32}|E[0-9]{2,3})$"
            references["description"] = ("Copy the exact array of case evidence references from the latest plan. "
                                         "A case-local alias such as E01 is accepted, as is its full 32-character ID.")
        specs.append({"name": name, "description": description, "input_schema": parameters})
    return specs


def call_signature(call: ToolCall) -> tuple[str, str] | None:
    if call.name not in TOOL_SPECS:
        return None
    schema, _ = TOOL_SPECS[call.name]
    try:
        args = schema.model_validate(call.input).model_dump(mode="json")
    except ValidationError:
        return None
    if "evidence_ids" in args:
        args["evidence_ids"] = sorted(args["evidence_ids"])
    return call.name, json.dumps(args, sort_keys=True, separators=(",", ":"))


@dataclass
class Observation:
    name: str
    evidence: list[Evidence] = field(default_factory=list)
    error: str | None = None
    saved_id: str | None = None
    supporting_ids: tuple[str, ...] = ()
    validation: ToolDiagnostic | None = None

    def payload(self) -> dict:
        if self.error:
            return {"error": self.error, "validation": self.validation.model_dump(mode="json") if self.validation else None}
        return {"evidence": [entry.model_dump(mode="json") for entry in self.evidence], "saved_id": self.saved_id}


class InvestigationTools:
    def __init__(self, case: Investigation, scenario: Scenario):
        if case.scenario != scenario.id:
            raise Rejected("case and scenario must match")
        self.case = case
        self.records = {record.id: record for record in scenario.records}
        self.anchor = self._record(scenario.anchor_invoice_id, Invoice)
        self.collected = {entry.source.id: entry for entry in case.evidence}
        self.queries: set[tuple[str, str]] = set()

    def _record(self, id_: str, expected: type[RecordT]) -> RecordT:
        record = self.records.get(id_)
        if not isinstance(record, expected):
            raise ToolRejected("record_out_of_scope", "record is outside the active case data")
        return record

    def _collect(self, name: str, records: list[SourceRecord]) -> Observation:
        collected = []
        for record in records:
            entry = self.collected.get(record.id)
            if entry is None:
                entry = Evidence(source=record)
                self.collected[record.id] = entry
                self.case.evidence.append(entry)
            collected.append(entry)
        return Observation(name, evidence=collected, supporting_ids=tuple(e.id for e in collected))

    def execute(self, call: ToolCall) -> Observation:
        spec = TOOL_SPECS.get(call.name)
        if spec is None:
            return Observation("unknown", error="tool is not permitted", validation=ToolDiagnostic(code="tool_not_allowed"))
        schema, _ = spec
        try:
            args = schema.model_validate(call.input)
            result = self._execute(call.name, args)
            if isinstance(args, InvoiceArgs):
                self.queries.add((call.name, args.invoice_id))
            elif isinstance(args, AccountArgs):
                self.queries.add((call.name, args.account))
            elif type(args) is SupplierArgs:
                self.queries.add((call.name, args.supplier_id))
            return result
        except ValidationError as exc:
            return Observation(call.name, error="invalid tool arguments", validation=_argument_diagnostic(call, exc))
        except ToolRejected as exc:
            return Observation(call.name, error=str(exc), validation=exc.diagnostic)

    @property
    def ready(self) -> bool:
        return not self.remaining_checks()

    def remaining_checks(self) -> list[dict[str, str]]:
        required = {
            ("get_invoice", self.anchor.id),
            ("find_related_invoices", self.anchor.id),
            ("find_shared_accounts", self.anchor.claimed_account),
            ("check_shared_arrangement", self.anchor.claimed_account),
        }
        for entry in self.case.evidence:
            invoice = entry.source
            if isinstance(invoice, Invoice) and invoice.claimed_account == self.anchor.claimed_account:
                required.update({("inspect_communication", invoice.id), ("get_supplier", invoice.supplier_id),
                                 ("get_transaction_history", invoice.supplier_id)})
        return [{"tool": name, "record": id_} for name, id_ in sorted(required - self.queries)]

    def _execute(self, name: str, args: StrictModel) -> Observation:
        records = self.records.values()
        if isinstance(args, InvoiceArgs):
            invoice = self._record(args.invoice_id, Invoice)
            if name == "get_invoice":
                return self._collect(name, [invoice])
            if name == "inspect_communication":
                return self._collect(name, [r for r in records if isinstance(r, (Communication, ChangeRecord))
                                            and r.invoice_id == invoice.id])
            return self._collect(name, [r for r in records if isinstance(r, Invoice) and r.id != invoice.id
                                        and r.supplier_id == invoice.supplier_id
                                        and invoice_key(r.number) == invoice_key(invoice.number)])
        if isinstance(args, AccountArgs):
            if not any(isinstance(r, Invoice) and r.claimed_account == args.account for r in records):
                raise ToolRejected("account_out_of_scope", "account is outside the active case data")
            if name == "find_shared_accounts":
                return self._collect(name, [r for r in records if isinstance(r, Invoice)
                                            and r.claimed_account == args.account])
            return self._collect(name, [r for r in records if isinstance(r, Arrangement) and r.account == args.account])
        if isinstance(args, VerificationArgs):
            return self._verify(args)
        if isinstance(args, FindingArgs):
            return self._record_finding(args)
        if isinstance(args, SupplierArgs):
            supplier = self._record(args.supplier_id, Supplier)
            if name == "get_supplier":
                return self._collect(name, [supplier])
            return self._collect(name, [r for r in records if isinstance(r, Transaction) and r.supplier_id == supplier.id])
        raise ToolRejected("arguments_mismatch", "tool arguments do not match the active tool")

    def _claim_refs(self, evidence_ids: list[str]) -> tuple[str, ...]:
        try:
            return evidence_refs(self.case, tuple(evidence_ids))
        except Rejected as exc:
            code = "duplicate_evidence_ids" if len(set(evidence_ids)) != len(evidence_ids) else "unknown_evidence_ids"
            raise ToolRejected(code, str(exc)) from None

    def _record_finding(self, args: FindingArgs) -> Observation:
        refs = self._claim_refs(args.evidence_ids)
        if not self.ready:
            raise ToolRejected("checks_incomplete", "complete the scoped evidence checks before recording a finding")
        candidate = next((item for item in candidates(self.case.evidence, self.anchor) if item.code == args.code), None)
        if candidate is None:
            raise ToolRejected("unsupported_classification", "evidence does not support this finding")
        if set(candidate.evidence_ids) != set(refs):
            raise ToolRejected("evidence_set_mismatch", "evidence does not support this finding")
        finding = next((item for item in self.case.findings if item.code == args.code), None)
        if finding is None:
            finding = Finding(code=candidate.code, basis=candidate.basis, description=candidate.description,
                              evidence_ids=candidate.evidence_ids)
            self.case.findings.append(finding)
        return Observation("record_finding", saved_id=finding.id, supporting_ids=finding.evidence_ids)

    def _verify(self, args: VerificationArgs) -> Observation:
        refs = self._claim_refs(args.evidence_ids)
        supplier = self._record(args.supplier_id, Supplier)
        candidate = verification_candidate(candidates(self.case.evidence, self.anchor))
        if candidate is None:
            raise ToolRejected("verification_not_supported", "case evidence does not support a verification task")
        supported = next((f for f in self.case.findings if f.code == candidate.code
                          and set(f.evidence_ids) == set(candidate.evidence_ids)), None)
        if not supported:
            raise ToolRejected("verification_finding_required", "record the prerequisite finding before creating the task")
        if set(refs) != set(supported.evidence_ids):
            raise ToolRejected("verification_evidence_mismatch", "use the exact supporting evidence from the prerequisite finding")
        if supplier.id not in self.collected:
            raise ToolRejected("supplier_record_required", "collect the supplier record before creating the task")
        if not any(e.id in refs and isinstance(e.source, Invoice) and e.source.supplier_id == supplier.id
                   for e in self.case.evidence):
            raise ToolRejected("supplier_not_linked", "verification evidence must include an invoice linked to this supplier")
        task = next((item for item in self.case.tasks if item.supplier_id == supplier.id), None)
        if task is None:
            task = VerificationTask(supplier_id=supplier.id, contact_on_file=supplier.master_contact, evidence_ids=refs)
            self.case.tasks.append(task)
        return Observation("create_verification_task", saved_id=task.id, supporting_ids=task.evidence_ids)
