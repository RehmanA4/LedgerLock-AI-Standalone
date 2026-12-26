"""Invoice normalization extracted from Countersign's services/ledger.py."""

import re


def invoice_key(number: str) -> str:
    """'INV-PR-20931', 'inv pr 20931' and 'INV/PR/20931' are the same invoice."""
    return re.sub(r"[^A-Z0-9]", "", number.upper())
