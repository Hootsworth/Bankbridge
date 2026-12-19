import tempfile, unittest
from pathlib import Path
from datetime import date
import books as b, local_books as lb, registers, statement
from import_help import local_csv, GUIDES


def voucher(kind, ref, dr, cr, amount="100", dt="2026-04-01"):
    return dict(
        type=kind,
        date=dt,
        ref=ref,
        memo="Sample",
        lines=[[dr, "Dr", amount], [cr, "Cr", amount]],
    )


class DesktopBooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "Demo.lakeside"
        self.csv = Path(tmp.name) / "import.csv"
        lb.setup(self.path, "Example", "2026-04-01")
        self.start, self.groups, self.accounts = (
            "2026-04-01",
            *lb.chart(self.path)[3:],
        )

    def report(self, view, start="2026-04-01", ledger=""):
        return lb.statement(self.path, start, "2027-03-31", view, ledger)

    def test_types(self):
        sample = [
            ("Opening", "Bank", "Capital"),
            ("Payment", "Rent", "Bank"),
            ("Receipt", "Bank", "Receivables"),
            ("Sales", "Receivables", "Sales"),
            ("Purchase", "Purchases", "Payables"),
            ("Debit Note", "Payables", "Purchases"),
            ("Credit Note", "Sales", "Receivables"),
            ("Journal", "Rent", "Payables"),
            ("Contra", "Cash", "Bank"),
        ]
        rows = [voucher(k, str(i), d, c) for i, (k, d, c) in enumerate(sample)]
        lb.save(self.path, rows)
        self.assertEqual({row[2] for row in self.report("Day book")[1]}, set(lb.TYPES))
        self.assertEqual(self.report("Trial balance")[1][-1][-2:], ("300.00", "300.00"))
        self.assertIn("Net profit ₹-200.00", self.report("Profit & loss")[2])
        self.assertIn("Assets ₹0.00", self.report("Balance sheet")[2])
        self.assertEqual(self.report("Cash book")[1][-1][-1], "100.00 Dr")
        self.assertEqual(len(self.report("Bank book")[1]), 4)
        self.assertEqual(len(self.report("Ledger statement", ledger="Sales")[1]), 2)

    def test_fiscal_periods(self):
        self.assertEqual(lb.year(date(2028, 2, 29)), ("2027-04-01", "2028-03-31"))
        lb.save(
            self.path,
            [
                voucher("Sales", "inv1", "Receivables", "Sales"),
                voucher("Payment", "p", "Rent", "Bank", "25", "2026-05-02"),
            ],
        )
        self.assertIn("-25.00", self.report("Profit & loss", "2026-05-01")[2])
        self.assertIn("Equity ₹75.00", self.report("Balance sheet", "2026-05-01")[2])
        self.assertIn(
            "100.00 Dr", self.report("Ledger statement", "2026-05-01", "Receivables")[2]
        )
        with self.assertRaises(ValueError):
            self.report("Day book", "2028-01-01")

    def test_nested_groups(self):
        lb.add(self.path, "Metro banks", "Bank accounts", True)
        lb.add(self.path, "Delhi", "Metro banks", True)
        lb.add(self.path, "Current", "Delhi")
        lb.save(self.path, [voucher("Receipt", "a", "Current", "Receivables")])
        self.assertEqual(self.report("Bank book")[1][0][3], "Current")
        with self.assertRaises(ValueError):
            lb.add(self.path, "current", "Delhi")

    def test_atomic_and_replay(self):
        entry = voucher("Payment", "p1", "Rent", "Bank")
        with self.assertRaisesRegex(ValueError, "Bank|bank"):
            lb.save(self.path, [entry, voucher("Payment", "p2", "Rent", "Capital")])
        self.assertFalse(self.report("Day book")[1])
        self.assertEqual(lb.save(self.path, [entry]), lb.save(self.path, [entry]))
        with self.assertRaisesRegex(ValueError, "Payment"):
            lb.save(self.path, [dict(entry, type="Journal")])
        self.assertEqual(len(self.report("Day book")[1]), 2)

    def test_reject(self):
        for x in [
            voucher("Contra", "a", "Bank", "Capital"),
            voucher("Receipt", "b", "Rent", "Cash"),
            voucher("Opening", "c", "Rent", "Capital"),
            voucher("Opening", "d", "Bank", "Capital", dt="2026-04-02"),
            voucher("Sales", "e", "Sales", "Bank"),
        ]:
            with self.assertRaises(ValueError):
                lb.save(self.path, [x])

    def load(self, text):
        self.csv.write_text(GUIDES["local"][1] + "\n" + text, encoding="utf-8-sig")
        return local_csv(self.csv, self.start, self.groups, self.accounts)

    def test_templates(self):
        for k, (_, headers, example, _) in GUIDES.items():
            self.csv.write_text(headers + "\n" + example)
            if k == "local":
                self.assertEqual(len(self.load(example)), 1)
            elif k == "returns":
                import tax_returns

                self.assertEqual(len(tax_returns.parse(self.csv)["rows"]), 1)
            elif k == "payout":
                import commerce

                self.assertEqual(len(commerce.payouts(self.csv)), 1)
            elif k == "bank":
                self.assertFalse(statement.parse(self.csv.read_bytes())["issues"])
            else:
                self.assertEqual(len(registers.read(self.csv, "Sales", k == "gst")), 1)

    def test_bad_cells(self):
        with self.assertRaises(ValueError) as ex:
            self.load(
                "01/04/2026,Payment,X,Rent,Rent,Dr,NaN\n31/02/2026,Payment,X,Rent,Bank,Cr,100"
            )
        self.assertIn("Row 2 · G · Amount", str(ex.exception))
        self.assertIn("Row 3 · A · Date", str(ex.exception))

    def test_duplicate_csv(self):
        with self.assertRaisesRegex(ValueError, "repeats"):
            self.load((GUIDES["local"][2] + "\n") * 2)

    def test_imbalance(self):
        with self.assertRaisesRegex(ValueError, "0.01"):
            self.load(GUIDES["local"][2].replace("Cr,3000", "Cr,2999.99"))

    def test_register_errors(self):
        self.csv.write_text(
            "Date,Invoice,Party,Ledger,Taxable,Total\n01/04/2026,A,Firm,Sales,100,123\n02/04/2026,B,Firm,Sales,abc,100"
        )
        with self.assertRaises(ValueError) as ex:
            registers.read(self.csv, "Sales")
        self.assertIn("F2 Total", str(ex.exception))
        self.assertIn("Expected 100.00", str(ex.exception))
        self.assertIn("E3 Taxable", str(ex.exception))

    def test_bank_errors(self):
        data = statement.parse(
            b"Date,Narration,Debit,Credit\n05/04/2026,Rent,10,5\n06/04/2026,Pay,abc,\n07/04/2026,Fees,1,200,"
        )
        self.assertIn("C2 Debit = 10", data["issues"][0])
        self.assertIn("D2 Credit = 5", data["issues"][0])
        self.assertIn("C3 Debit = abc", data["issues"][1])
        self.assertIn("found 5", data["issues"][2])

    def test_missing_quotes(self):
        with self.assertRaisesRegex(ValueError, "CSV line 2"):
            statement.parse(b'Date,Narration,Debit,Credit\n01/04/26,"Rent,100,')
