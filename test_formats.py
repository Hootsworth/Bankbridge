import unittest, io, zipfile
from openpyxl import Workbook
from statement import parse, money


def workbook(*rows):
    w = Workbook()
    for row in rows:
        w.active.append(row)
    out = io.BytesIO()
    w.save(out)
    return out.getvalue()


class Formats(unittest.TestCase):
    def test_dimension(self):
        blob = workbook(
            ["Date", "Narration", "Debit", "Credit"], [45658, "Example", 10, None]
        )
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(blob)) as z, zipfile.ZipFile(out, "w") as dest:
            for item in z.namelist():
                dest.writestr(item, z.read(item).replace(b"A1:D2", b"A1:A1"))
        self.assertEqual(parse(out.getvalue())["rows"][0]["date"], "2025-01-01")

    def test_broken_headers(self):
        data = workbook(
            ["Statement"],
            ["Txn", "Transaction", "Withdrawal", "Deposit"],
            ["Date", "Remarks", "Amt", "Amt"],
            ["5 April 2025", "TEST", "₹ 1,23,456.78 Dr", "–"],
        )
        self.assertEqual(parse(data)["rows"][0]["amount"], "-123456.78")

    def test_repeated(self):
        header = ["Txn Date", "Description", "Debit", "Credit"]
        result = parse(
            workbook(
                header,
                ["01/01/25", "A", 2, None],
                ["Page 2 of 2"],
                header,
                ["02/01/25", "B", None, 12],
                ["Grand Total", None, 2, 12],
            )
        )
        self.assertEqual(len(result["rows"]), 2)
        self.assertFalse(result["issues"])

    def test_encoded(self):
        text = "Date;Particulars;Amount;Dr/Cr\n5-Jun-2025;शुल्क;1,00,000;Dr"
        self.assertEqual(parse(text.encode("utf-16"))["rows"][0]["description"], "शुल्क")

    def test_html(self):
        self.assertEqual(
            parse(
                b"<html><table><tr><th>Date<th></th></th></tr><tr><td>Date</td><td>Details</td><td>Amount</td></tr><tr><td>01-04-25</td><td>A &amp; B</td><td>55 Cr</td></tr></table>"
            )["rows"][0]["description"],
            "A & B",
        )

    def test_wrong_amounts(self):
        for s in ["1,2", "1,234,56", "12,30", "(-20)", "1.001", "1e3"]:
            with self.assertRaises(ValueError):
                money(s)

    def test_formula(self):
        with self.assertRaisesRegex(ValueError, "formula"):
            parse(
                workbook(
                    ["Date", "Description", "Debit", "Credit"],
                    ["1/1/25", "test", "=1+2", None],
                )
            )

    def test_conflict(self):
        for row in [
            "01/01/25,Test,100 Dr,Cr",
            "01/01/25,Test,100,",
            "01/01/25,Test,-100,Cr",
        ]:
            self.assertTrue(
                parse(("Date,Narration,Amount,Dr/Cr\n" + row).encode())["issues"]
            )

    def test_ambiguous(self):
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            parse(b"Date,Description,Debit,Credit,Debit\n1/1/25,Test,5,,1")

    def test_accounts(self):
        with self.assertRaisesRegex(ValueError, "Separate"):
            parse(
                b"Account No: 123456789\nAccount No: 987654321\nDate,Description,Debit,Credit\n1/1/25,Test,1,"
            )
