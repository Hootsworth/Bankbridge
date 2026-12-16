import unittest
from unittest.mock import patch
from xml.etree.ElementTree import fromstring
import statement, tally
from test_formats import workbook
from test_bank_read import ENTRY, OTHER, result, voucher, BANK

HEADERS = "S.N | Tran.ID | Value Date | Transaction Date | Posted Date | cheque No / Ref Number | Remarks (Narration) | Widthdrawal Amt | Deposit Amt | Balance".split(
    " | "
)
PAY = [
    1,
    "T12345",
    "02/08/2024",
    "01/08/2024",
    "03/08/2024",
    None,
    "Cash withdrawal",
    125,
    None,
    875,
]
REC = [
    2,
    None,
    "03/08/2024",
    "01/08/2024",
    "04/08/2024",
    "001234",
    "NEFT / Customer",
    None,
    250,
    1125,
]


class BankLayout(unittest.TestCase):
    def test_offsets(self):
        for offset in (0, 16):
            for spelling in [
                "Widthdrawal Amt",
                "Withdrawal Amt",
                "Withdrawal Amt (INR)",
            ]:
                headers = HEADERS.copy()
                headers[7] = spelling
                data = statement.parse(
                    workbook(*([["Statement details"]] * offset), headers, PAY, REC)
                )
                self.assertEqual(data["headers"], {"Sheet": offset + 1})
                self.assertFalse(data["issues"])
                self.assertEqual(
                    [
                        (r["row"], r["date"], r["amount"], r["reference"])
                        for r in data["rows"]
                    ],
                    [
                        (offset + 2, "2024-08-01", "-125.00", "T12345"),
                        (offset + 3, "2024-08-01", "250.00", "001234"),
                    ],
                )

    def test_manual_17(self):
        data = statement.parse(
            workbook(*([[]] * 16), HEADERS, PAY, REC),
            {
                "header": "17",
                "date": "D",
                "description": "G",
                "ref": "B",
                "in": "I",
                "out": "H",
                "balance": "J",
            },
        )
        self.assertEqual(len(data["rows"]), 2)
        self.assertFalse(data["issues"])

    def test_wrong_date_has_specific_error(self):
        bad = PAY.copy()
        bad[3] = "31/02/2024"
        data = statement.parse(workbook(*([[]] * 16), HEADERS, bad))
        self.assertIn("row 18", data["issues"][0])
        self.assertIn("header found on row 17", data["issues"][-1])

    def test_empty_preamble(self):
        data = statement.parse(workbook(*([[]] * 16), HEADERS, PAY))
        self.assertEqual(data["rows"][0]["row"], 18)


def lookup():
    return tally.bank_entries("Demo", BANK, "2024-08-01", "2024-08-01", 9000)


def daybook(body):
    return fromstring("<ENVELOPE><TALLYMESSAGE>" + body + "</TALLYMESSAGE></ENVELOPE>")


class VoucherScope(unittest.TestCase):
    def test_unrelated_xml_node(self):
        xml = result(
            voucher(ENTRY + OTHER, "20240801", "<OTHERDATA><VOUCHER/></OTHERDATA>")
        )
        xml.find("BODY").append(fromstring("<VOUCHER/>"))
        with patch("tally.request", return_value=xml) as read:
            self.assertEqual(len(lookup()), 1)
            self.assertEqual(read.call_count, 1)

    def test_no_number_needed(self):
        xml = result(
            "<VOUCHER><VOUCHERDATE>01/08/2024</VOUCHERDATE>"
            + ENTRY
            + OTHER
            + "</VOUCHER>"
        )
        with patch("tally.request", return_value=xml):
            self.assertEqual(lookup()[0]["date"], "2024-08-01")

    def test_daybook_recovery_no_write(self):
        empty = result("<VOUCHER/>")
        alternate = daybook(
            voucher(ENTRY + OTHER, "20240801") + voucher(OTHER + OTHER, "20240801")
        )
        with patch("tally.request", side_effect=[empty, empty, alternate]) as fetch:
            self.assertEqual(lookup()[0]["number"], "314")
            docs = [fromstring(call.args[0]) for call in fetch.call_args_list]
            self.assertTrue(
                all(doc.findtext("HEADER/TALLYREQUEST") == "Export" for doc in docs)
            )
            self.assertEqual(docs[-1].findtext("HEADER/ID"), "DayBook")
            self.assertEqual(docs[-1].findtext(".//SVFROMDATE"), "01-Aug-2024")

    def test_missing_data_blocks(self):
        empty = result("<VOUCHER/>")
        with patch("tally.request", side_effect=[empty, result(""), daybook("")]):
            with self.assertRaisesRegex(tally.VoucherReadError, "no voucher date"):
                lookup()

    def test_wrong_master_blocks(self):
        empty = result("<VOUCHER><MASTERID>99</MASTERID></VOUCHER>")
        with patch(
            "tally.request",
            side_effect=[empty, empty, daybook(voucher(ENTRY + OTHER, "20240801"))],
        ):
            with self.assertRaisesRegex(tally.VoucherReadError, "did not confirm"):
                lookup()
