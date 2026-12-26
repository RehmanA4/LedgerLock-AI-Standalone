"""Regression for the invoice key extracted from the Countersign ledger."""

from ledgerlock.normalization import invoice_key


def test_invoice_number_punctuation_and_case_normalize_to_the_same_key():
    assert invoice_key("INV/PR/20931") == "INVPR20931"
    assert invoice_key("inv-pr 20931") == "INVPR20931"
