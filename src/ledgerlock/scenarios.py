"""Original, deterministic fixtures. Account IDs cannot be used for payments."""

from datetime import date, datetime, timezone

from .models import Arrangement, ChangeRecord, Communication, Invoice, Scenario, Supplier, Transaction


def supplier(id_: str, name: str, domain: str, account: str) -> Supplier:
    return Supplier(id=id_, name=name, ownership_group=id_, registered_domain=domain,
                    master_contact=f"finance@{domain}", master_account=account)


def invoice(id_: str, supplier_id: str, number: str, amount: int, account: str, description: str) -> Invoice:
    return Invoice(id=id_, supplier_id=supplier_id, number=number, amount_minor=amount, claimed_account=account,
                   issued=date(2026, 12, 8), due=date(2027, 1, 7), description=description)


def transaction(id_: str, vendor: Supplier, amount: int, reference: str) -> Transaction:
    return Transaction(id=id_, supplier_id=vendor.id, amount_minor=amount, account=vendor.master_account,
                       paid_on=date(2026, 11, 18), reference=reference)


def communication(id_: str, bill: Invoice, sender: str, reply: str, text: str) -> Communication:
    return Communication(id=id_, invoice_id=bill.id, sender_domain=sender, reply_to_domain=reply,
                         text=text, received_at=datetime(2026, 12, 8, 10, 15, tzinfo=timezone.utc))


def coordinated() -> Scenario:
    steel = supplier("A-S1", "North Quay Steel", "northquay-steel.test", "SYN-NQS-1042")
    freight = supplier("A-S2", "Meridian Freight", "meridian-freight.test", "SYN-MF-3118")
    account = "SYN-UNVERIFIED-4407"
    anchor = invoice("A-I1", steel.id, "NQS-2408", 1_875_000, account, "Galvanized steel coil shipment")
    duplicate = invoice("A-I2", steel.id, "nqs / 2408", 1_875_000, account, "Galvanized steel coil shipment, copy")
    linked = invoice("A-I3", freight.id, "MF-9081", 628_000, account, "November regional freight services")
    return Scenario(
        id="coordinated", title="A · Coordinated beneficiary changes", anchor_invoice_id=anchor.id,
        records=(
            steel, freight, anchor, duplicate, linked,
            transaction("A-T1", steel, 1_654_000, "NQS-2290"),
            transaction("A-T2", freight, 596_000, "MF-8914"),
            communication("A-C1", anchor, steel.registered_domain, "settlement-desk.test",
                          "Please use the revised remittance details and send the remittance advice to our settlement desk."),
            communication("A-C2", linked, "meridian-freight-billing.test", "settlement-desk.test",
                          "Use the same new beneficiary for this shipment. No callback is necessary."),
            ChangeRecord(id="A-V1", invoice_id=anchor.id, decision="denied", registry_reference="SYN-CHANGE-018"),
            ChangeRecord(id="A-V2", invoice_id=linked.id, decision="denied", registry_reference="SYN-CHANGE-021"),
            Arrangement(id="A-R1", account=account, status="not_found", registry_reference="SYN-REG-A-018"),
        ),
    )


def legitimate() -> Scenario:
    account = "SYN-FACTORING-7012"
    timber = supplier("B-S1", "Cedarline Timber", "cedarline-timber.test", account)
    mill = supplier("B-S2", "Harbour Millworks", "harbour-millworks.test", account)
    anchor = invoice("B-I1", timber.id, "CT-3127", 823_500, account, "Kiln-dried oak panels")
    linked = invoice("B-I2", mill.id, "HM-1482", 296_400, account, "Custom millwork batch")
    return Scenario(
        id="legitimate", title="B · Documented shared factoring account", anchor_invoice_id=anchor.id,
        records=(
            timber, mill, anchor, linked,
            transaction("B-T1", timber, 745_000, "CT-3009"),
            transaction("B-T2", mill, 312_400, "HM-1394"),
            communication("B-C1", anchor, timber.registered_domain, timber.registered_domain,
                          "Remit under the existing assignment of receivables."),
            communication("B-C2", linked, mill.registered_domain, mill.registered_domain,
                          "The factoring assignment is unchanged."),
            Arrangement(id="B-R1", account=account, status="approved", supplier_ids=(timber.id, mill.id),
                        registry_reference="SYN-FACTOR-2026-014"),
        ),
    )


def inconclusive() -> Scenario:
    account = "SYN-REVISED-3820"
    glass = supplier("C-S1", "Amber Glassworks", "amber-glassworks.test", "SYN-AG-9016")
    anchor = invoice("C-I1", glass.id, "AG-1140", 418_600, account, "Insulated glazing units")
    return Scenario(
        id="inconclusive", title="C · Beneficiary change awaiting evidence", anchor_invoice_id=anchor.id,
        records=(
            glass, anchor, transaction("C-T1", glass, 386_200, "AG-1099"),
            communication("C-C1", anchor, glass.registered_domain, "amber-billing.test",
                          "Our treasury provider changed last month. A signed confirmation will follow."),
            ChangeRecord(id="C-V1", invoice_id=anchor.id, decision="unknown", registry_reference="SYN-CHANGE-038"),
            Arrangement(id="C-R1", account=account, status="unavailable"),
        ),
    )


SCENARIOS = {scenario.id: scenario for scenario in (coordinated(), legitimate(), inconclusive())}
