from unittest import TestCase
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

import statement
import tally

BANK = "Savings & current"
PART = "<ALLLEDGERENTRIES.LIST><AMOUNT>25</AMOUNT></ALLLEDGERENTRIES.LIST>"
ENTRY = "<LEDGERENTRIES.LIST><LEDGERNAME>Savings &amp; current</LEDGERNAME><AMOUNT>-25.00</AMOUNT></LEDGERENTRIES.LIST>"
OTHER = "<LEDGERENTRIES.LIST><LEDGERNAME>Customer</LEDGERNAME><AMOUNT>25</AMOUNT></LEDGERENTRIES.LIST>"


def result(body):
    return fromstring(
        "<ENVELOPE><BODY><DATA><COLLECTION>"
        + body
        + "</COLLECTION></DATA></BODY></ENVELOPE>"
    )


def voucher(data, date="20251201", extra=""):
    return (
        "<VOUCHER><DATE>"
        + date
        + "</DATE><VOUCHERNUMBER>314</VOUCHERNUMBER><MASTERID>918</MASTERID>"
        + extra
        + data
        + "</VOUCHER>"
    )


def read():
    return tally.bank_entries("Demo", BANK, "2025-12-01", "2025-12-31", 9000)


class BankRead(TestCase):
    def test_scoped_bank_and_fallback(self):
        with patch(
            "tally.request",
            side_effect=[result(voucher(PART)), result(voucher(ENTRY + OTHER))],
        ) as fetch:
            self.assertEqual(read()[0]["amount"], "25.00")
            self.assertEqual(fetch.call_count, 2)
            for call in fetch.call_args_list:
                doc = fromstring(call.args[0])
                self.assertEqual(doc.findtext(".//TALLYREQUEST"), "Export")
                self.assertEqual(doc.findtext(".//SVLEDGERNAME"), BANK)
                self.assertEqual(doc.findtext(".//COLLECTION/TYPE"), "Voucher : Ledger")
                self.assertEqual(doc.findtext(".//CHILDOF"), "##SVLedgerName")
            self.assertIn(b"LedgerEntries.*", fetch.call_args_list[1].args[0])

    def test_placeholder(self):
        body = voucher(
            "<ALLLEDGERENTRIES.LIST/>" + ENTRY + OTHER + "<LEDGERENTRIES.LIST/>"
        )
        with patch("tally.request", return_value=result(body)) as fetch:
            self.assertEqual(read()[0]["ledger"], "Customer")
            self.assertEqual(fetch.call_count, 1)

    def test_outside_period_and_cancelled(self):
        body = (
            voucher("", date="20251001")
            + voucher("", extra="<ISCANCELLED>Yes</ISCANCELLED>")
            + voucher(ENTRY + OTHER)
        )
        with patch("tally.request", return_value=result(body)):
            self.assertEqual(len(read()), 1)

    def test_no_silent_drop(self):
        with patch("tally.request", side_effect=[result(voucher(PART)), result("")]):
            with self.assertRaisesRegex(tally.VoucherReadError, "omitted vouchers"):
                read()

    def test_identifiable_failure(self):
        with patch("tally.request", return_value=result(voucher(PART))):
            with self.assertRaisesRegex(tally.VoucherReadError, "#314"):
                read()

    def test_malformed_amount(self):
        with patch(
            "tally.request",
            return_value=result(voucher(ENTRY.replace("-25.00", "12,34") + OTHER)),
        ):
            with self.assertRaises(tally.VoucherReadError):
                read()

    def test_alternate_columns(self):
        for name in ("Receipt", "Reciept"):
            data = statement.parse(
                f"Date,Narration,Payment,{name},Ledger,Voucher,Status\n01/12/2025,A,10,,Paper,Payment,Ready\n02/12/2025,B,,11,Lotus,Receipt,Pending".encode()
            )
            self.assertFalse(data["issues"])
            self.assertEqual([r["amount"] for r in data["rows"]], ["-10.00", "11.00"])
            self.assertEqual(data["rows"][0]["supplied"], "Paper")
