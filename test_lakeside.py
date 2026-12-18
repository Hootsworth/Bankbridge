import io, json, threading, unittest, tempfile
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from openpyxl import Workbook
import engine as e, tally, statement
from workspace import headings

LEDGERS = {
    "Bank": "Bank Accounts",
    "Vendor": "Sundry Creditors",
    "Fees": "Indirect Expenses",
    "Customer": "Sundry Debtors",
}
DATA = b"Date,Narration,Debit,Credit,Ledger\n01/04/2025,Transfer,100,,Vendor\n02/04/2025,Payment,100,,Vendor\n"


class Combined(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.j = e.Journal(Path(folder.name) / "db")
        self.data = statement.parse(DATA)
        self.row = self.data["rows"][0]
        self.parts = [("Vendor", D("-95"), "INV & 1"), ("Fees", D("-5"), "")]
        self.args = self.j, self.data, "Corp", "Bank", 9000
        self.cancel = threading.Event()
        snapshot = patch("engine.snapshot", return_value=(LEDGERS, []))
        self.snap = snapshot.start()
        self.addCleanup(snapshot.stop)

    def review(self, edits=None):
        return e.review(self.data, "Corp", "Bank", LEDGERS, [], self.j, [], edits)[0]

    @patch("tally.outstanding", return_value={("Vendor", "INV & 1"): D(95)})
    @patch("tally.send")
    def test_dry_run_then_send(self, send, bills):
        rows = self.review({0: self.parts})
        queue = e.prepare(*self.args, rows)
        self.assertEqual(len(queue), 2)
        send.assert_not_called()
        self.assertFalse(self.j.history())
        self.assertFalse(self.j.events())
        self.assertIn("Dr 95.00", e.preview(rows, "Corp", "Bank", [], True))
        e.post(*self.args, rows, self.cancel)
        self.assertEqual(send.call_count, 2)
        root = ET.fromstring(send.call_args_list[0].args[0])
        self.assertEqual(
            [x.findtext("AMOUNT") for x in root.iter("ALLLEDGERENTRIES.LIST")],
            ["100.00", "-95.00", "-5.00"],
        )
        bill = root.find(".//BILLALLOCATIONS.LIST")
        self.assertEqual(
            (bill.findtext("NAME"), bill.findtext("BILLTYPE"), bill.findtext("AMOUNT")),
            ("INV & 1", "Agst Ref", "-95.00"),
        )
        with self.assertRaises(ValueError):
            e.post(*self.args, rows, self.cancel)
        self.assertEqual(send.call_count, 2)

    def test_net_settlement(self):
        parts = e.allocation(
            [("Customer", "105.25", ""), ("Fees", "-5.25", "")],
            {"amount": "100.00"},
            "Bank",
            LEDGERS,
        )
        self.assertEqual(sum(x[1] for x in parts), 100)

    def test_invalid_splits(self):
        for ledger, value, ref in [
            ("Bank", "-100", ""),
            ("Missing", "-100", ""),
            ("Fees", "-100", "INV"),
            ("Vendor", "-99.99", ""),
            ("Vendor", "-100.001", ""),
            ("Fees", "NaN", ""),
        ]:
            with self.assertRaises(ValueError):
                e.allocation([(ledger, value, ref)], self.row, "Bank", LEDGERS)

    @patch("tally.send")
    def test_cross_row_bill_overuse(self, send):
        rows = self.review({0: self.parts, 1: self.parts})
        for balance in [D(100), D(-190), D(0)]:
            with patch(
                "tally.outstanding", return_value={("Vendor", "INV & 1"): balance}
            ), self.assertRaises(ValueError):
                e.post(*self.args, rows, self.cancel)
        send.assert_not_called()
        self.assertFalse(self.j.history())

    @patch("tally.send")
    def test_stale_bill(self, send):
        with patch(
            "tally.outstanding", side_effect=[{("Vendor", "INV & 1"): D(100)}, {}]
        ), self.assertRaises(ValueError):
            e.post(*self.args, self.review({0: self.parts}), self.cancel)
        send.assert_not_called()
        self.assertFalse(self.j.history())

    def test_ambiguous_split_response(self):
        rows = self.review({0: [("Fees", D("-100"), "")]})
        hit = dict(
            date=self.row["date"],
            amount="-100.00",
            ledger="Fees",
            description="BB-" + rows[0]["id"][:12],
        )
        with patch("tally.send", side_effect=TimeoutError), patch(
            "tally.bank_entries", return_value=[hit]
        ), self.assertRaises(ValueError):
            e.post(*self.args, rows, self.cancel)
        self.assertEqual(self.j.history()[rows[0]["id"]], "pending")

    def test_bill_xml(self):
        node = ET.fromstring(
            "<ENVELOPE><COLLECTION><BILL NAME='Inv'><LEDGERNAME>Customer</LEDGERNAME><CLOSINGBALANCE>-300.50</CLOSINGBALANCE></BILL></COLLECTION></ENVELOPE>"
        )
        with patch("tally.request", return_value=node) as req:
            self.assertEqual(
                tally.outstanding("C & Co", 9000), {("Customer", "Inv"): D("-300.50")}
            )
            self.assertEqual(
                ET.fromstring(req.call_args.args[0]).findtext(".//SVCURRENTCOMPANY"),
                "C & Co",
            )
            node[0].append(node[0][0])
            with self.assertRaises(ValueError):
                tally.outstanding("Corp", 9000)

    def test_draft_isolation(self):
        rows = self.review()
        self.j.setting(
            e.draft_key("Corp", "Bank", rows), json.dumps({0: self.parts}, default=str)
        )
        self.assertEqual(
            e.restore_draft(self.j, "Corp", "Bank", rows, LEDGERS), {0: self.parts}
        )
        for company, order in [("Other", rows), ("Corp", rows[::-1])]:
            with self.assertRaises(ValueError):
                e.restore_draft(self.j, company, "Bank", order, LEDGERS)
        rows[0]["status"] = "Pending"
        self.assertFalse(e.restore_draft(self.j, "Corp", "Bank", rows, LEDGERS))

    def test_excel_template(self):
        book = Workbook()
        book.active.append(["Cover"])
        tab = book.create_sheet("Payments")
        tab["A17"] = "When"
        tab["B17"] = "Why"
        tab["C17"] = "Net"
        tab.append(["01/04/2025", "Fees", -100])
        tab.append(["When", "Why", "Net"])
        tab.append(["02/04/2025", "Income", 105])
        file = self.j.path.parent / "book.xlsx"
        book.save(file)
        m = dict(
            sheet="Payments",
            header="17",
            date="A",
            description="B",
            amount="C",
            signed=True,
        )
        m["signature"] = headings(file, m)
        data = e.parse_file(file, m)
        self.assertEqual([r["row"] for r in data["rows"]], [18, 20])
        self.assertFalse(data["issues"])
        tab["C17"] = "Balance"
        book.save(file)
        with self.assertRaisesRegex(ValueError, "headings changed"):
            e.parse_file(file, m)

    def test_endpoint_order(self):
        rows = self.data["rows"]
        rows[0]["balance"] = "400"
        rows[1]["balance"] = "300"
        for seq in [rows, rows[::-1]]:
            self.assertIn("opening 500.00", statement.balance_summary(seq))

    def test_two_bills_one_party(self):
        parts = e.allocation(
            [("Vendor", "-40", "A"), ("Vendor", "-60", "B")], self.row, "Bank", LEDGERS
        )
        root = ET.fromstring(
            tally.vouchers("Corp", "Bank", [self.review({0: parts})[0]])
        )
        self.assertEqual(len(root.findall(".//ALLLEDGERENTRIES.LIST")), 2)
        self.assertEqual(
            [n.text for n in root.findall(".//BILLALLOCATIONS.LIST/AMOUNT")],
            ["-40.00", "-60.00"],
        )

    def test_duplicate_bill_lines(self):
        with self.assertRaises(ValueError):
            e.allocation(
                [("Vendor", "-40", "A"), ("Vendor", "-60", "A")],
                self.row,
                "Bank",
                LEDGERS,
            )
