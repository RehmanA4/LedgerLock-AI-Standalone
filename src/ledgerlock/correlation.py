"""Deterministic finding candidates and evidence-backed graph projection."""

from dataclasses import dataclass
from itertools import combinations

from .normalization import invoice_key
from .models import (
    Arrangement, Basis, ChangeRecord, Communication, Evidence, FindingCode, Graph, GraphNode,
    Investigation, Invoice, Relationship, Supplier, Transaction,
)


class Rejected(ValueError):
    """A case-scoped request failed validation."""


def evidence_refs(case: Investigation, requested: tuple[str, ...]) -> tuple[str, ...]:
    known = {entry.id for entry in case.evidence}
    if not requested or len(set(requested)) != len(requested) or not set(requested) <= known:
        raise Rejected("evidence IDs must be unique and collected in this case")
    return requested


@dataclass(frozen=True)
class Candidate:
    code: FindingCode
    basis: Basis
    description: str
    evidence_ids: tuple[str, ...]


def candidates(evidence: list[Evidence], anchor: Invoice) -> list[Candidate]:
    """Only collected sources may support a finding. Scope results to the anchor's beneficiary."""
    account = anchor.claimed_account
    invoices = [e for e in evidence if isinstance(e.source, Invoice) and e.source.claimed_account == account]
    suppliers = {e.source.id: e for e in evidence if isinstance(e.source, Supplier)}
    invoice_ids = {e.source.id for e in invoices}
    supplier_ids = {e.source.supplier_id for e in invoices}
    communications = [e for e in evidence if isinstance(e.source, Communication) and e.source.invoice_id in invoice_ids]
    changes = [e for e in evidence if isinstance(e.source, ChangeRecord) and e.source.invoice_id in invoice_ids]
    arrangements = [e for e in evidence if isinstance(e.source, Arrangement) and e.source.account == account]
    history = [e for e in evidence if isinstance(e.source, Transaction) and e.source.supplier_id in supplier_ids]
    known_suppliers = [e for id_, e in suppliers.items() if id_ in supplier_ids]
    groups = {e.source.ownership_group for e in known_suppliers}
    historical_mismatch = [e for e in history if e.source.account != account]
    denied = [e for e in changes if e.source.decision == "denied"]
    reply_discrepancies = [e for e in communications if e.source.sender_domain != e.source.reply_to_domain]
    duplicates = [e for e in invoices if e.source.id != anchor.id and e.source.supplier_id == anchor.supplier_id
                  and invoice_key(e.source.number) == invoice_key(anchor.number)]
    approved = [e for e in arrangements if e.source.status == "approved" and e.source.registry_reference
                and supplier_ids <= set(e.source.supplier_ids)]
    recorded_candidates: list[Candidate] = []

    def add(code: FindingCode, basis: Basis, description: str, sources: list[Evidence]) -> None:
        ids = tuple(dict.fromkeys(e.id for e in sources))
        recorded_candidates.append(Candidate(code, basis, description, ids))

    if not any(e.source.id == anchor.id for e in invoices):
        return recorded_candidates
    if len(supplier_ids) > 1:
        add("shared_beneficiary", "observed", "Invoices attributed to different suppliers name the same beneficiary.",
            invoices)
    if historical_mismatch:
        add("historical_account_mismatch", "observed", "Prior synthetic transactions used a different account.",
            invoices + historical_mismatch)
    if duplicates:
        original = next(e for e in invoices if e.source.id == anchor.id)
        add("duplicate_invoice", "observed", "Same supplier and normalized invoice number appear more than once.",
            [original, *duplicates])
    if denied:
        add("unauthorized_beneficiary_change", "observed", "Independent synthetic change logs record a denial.",
            invoices + denied)
    if reply_discrepancies:
        add("communication_discrepancy", "observed", "Sender and reply domains differ. Sender identity is unverified.",
            reply_discrepancies)
    if approved and len(supplier_ids) > 1:
        add("documented_shared_arrangement", "observed", "An approved synthetic registry record covers the observed suppliers.",
            invoices + approved)

    if len(groups) > 1 and denied and not approved:
        add("potential_coordination", "inferred",
            "Unrelated suppliers share a claimed account and independent evidence contradicts a change. Review for coordination.",
            invoices + known_suppliers + denied + arrangements)
    elif not (approved and len(supplier_ids) > 1 and not (denied or reply_discrepancies or historical_mismatch or duplicates)):
        add("verification_required", "inferred", "Available evidence does not establish an authorized explanation.",
            invoices + known_suppliers + communications + changes + arrangements + historical_mismatch)
    return recorded_candidates


def verification_candidate(items: list[Candidate]) -> Candidate | None:
    return next((item for item in items if item.code in ("potential_coordination", "verification_required")), None)


def build_graph(case: Investigation) -> Graph:
    nodes: dict[str, GraphNode] = {}
    edges: list[Relationship] = []

    def link(source: str, target: str, relation: str, refs: tuple[str, ...], basis: Basis = "observed") -> None:
        if source in nodes and target in nodes:
            evidence_refs(case, refs)
            edges.append(Relationship(id=f"{source}:{relation}:{target}", source=source, target=target,
                                      relation=relation, basis=basis, evidence_ids=refs))

    for entry in case.evidence:
        item = entry.source
        label = item.id
        account = None
        if isinstance(item, Supplier):
            label, account = item.name, item.master_account
        elif isinstance(item, Invoice):
            label, account = item.number, item.claimed_account
        elif isinstance(item, Transaction):
            label, account = item.reference, item.account
        elif isinstance(item, Arrangement):
            label, account = item.registry_reference or f"Registry {item.status}", item.account
        elif isinstance(item, Communication):
            label = f"Message from {item.sender_domain}"
        elif isinstance(item, ChangeRecord):
            label = item.registry_reference
        nodes[item.id] = GraphNode(id=item.id, kind=item.kind, label=label)
        if account:
            nodes[account] = GraphNode(id=account, kind="account", label=account)

    for entry in case.evidence:
        item = entry.source
        refs = (entry.id,)
        if isinstance(item, Supplier):
            link(item.id, item.master_account, "account_on_file", refs)
        elif isinstance(item, Invoice):
            link(item.id, item.supplier_id, "claims_supplier", refs)
            link(item.id, item.claimed_account, "requests_beneficiary", refs)
        elif isinstance(item, Transaction):
            link(item.id, item.supplier_id, "transaction_for_supplier", refs)
            link(item.id, item.account, "historically_paid_account", refs)
        elif isinstance(item, Communication):
            link(item.id, item.invoice_id, "communication_about_invoice", refs)
        elif isinstance(item, ChangeRecord):
            link(item.id, item.invoice_id, "change_log_for_invoice", refs)
        elif isinstance(item, Arrangement):
            link(item.id, item.account, "registry_lookup_for_account", refs)
            if item.status == "approved":
                for supplier_id in item.supplier_ids:
                    link(item.id, supplier_id, "covers_supplier", refs)

    owners = {e.source.id: e.source.ownership_group for e in case.evidence if isinstance(e.source, Supplier)}
    for finding in case.findings:
        if finding.code == "potential_coordination":
            linked = sorted({e.source.supplier_id for e in case.evidence
                             if e.id in finding.evidence_ids and isinstance(e.source, Invoice)})
            for left, right in combinations(linked, 2):
                if left in owners and right in owners and owners[left] != owners[right]:
                    link(left, right, "potential_coordination", finding.evidence_ids, "inferred")
    return Graph(nodes=list(nodes.values()), edges=edges)
