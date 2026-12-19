import tempfile, unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import books as b, operations as o, controls as c, local_books as lb, supply as gst, documents

D = "2023-04-01"
END = "2024-03-31"
GST = "27AAPFU0939F1ZV"


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = p = Path(tmp.name) / "studio.lakeside"
        self.addCleanup(c.logout, p)
        lb.setup(p, "Demo", D)
        lb.add(p, "Client", "Customers")

    def report(self, day=END):
        return b.report(self.p, day)

    def test_counter(self):
        p = self.p
        o.open_shift(p, "A", D, "Cash", "Bank", "30")
        o.counter(p, "A", "S", D, "20", "50", "30")
        with self.assertRaisesRegex(ValueError, "overlaps"):
            o.open_shift(p, "B", D, "Cash", "Bank", "50")
        with self.assertRaisesRegex(ValueError, "differences"):
            o.close_shift(p, "A", D, "51", "50", "30", "")
        o.close_shift(p, "A", D, "50", "50", "30", "")
        o.open_shift(p, "B", D, "Cash", "Bank", "50")
        o.counter(p, "B", "R", D, "5", "0", "30", "S")
        with self.assertRaisesRegex(ValueError, "refundable"):
            o.counter(p, "B", "R2", D, "0", "0", "1", "S")
        self.assertEqual(o.close_shift(p, "B", D, "45", "0", "-30", ""), [0, 0, 0])
        self.assertEqual(self.report()["income"], "65.00")
        self.assertEqual(len(self.report()["journal"]), 2)
        with self.assertRaisesRegex(ValueError, "closed"):
            o.counter(p, "B", "S2", D, "5", "0", "0")

    def test_projects(self):
        p = self.p
        o.open_shift(p, "A", D, "Cash", "Bank", "30")
        o.counter(p, "A", "S", D, "1.01", "0", "0")
        for name in ("a", "b"):
            o.project(p, name, "City", "Office")
        o.allocation_class(p, "Shared", "a", "b", "50")
        o.assign(p, "S", "Shared")
        o.plan(p, "Budget", "B", D, "a", "In", "1", "test")
        o.plan(p, "Scenario", "T", D, "a", "Out", "5", "test")
        rows = o.projects(p, D, END)
        self.assertEqual(rows[0][3:], ("0.51", "1.00", "-0.49", "-5.00", "-4.49"))
        self.assertEqual(rows[1][3], "0.50")
        self.assertEqual(self.report()["income"], "1.01")
        with self.assertRaisesRegex(ValueError, "already"):
            o.assign(p, "S", "Shared")

    def test_fx(self):
        p = self.p
        o.fx_invoice(p, "IN", D, "Sales", "Client", "Sales", "USD", "100", "80")
        o.fx_move(p, "IN", "paid", D, "82", "40", "Bank")
        with self.assertRaisesRegex(ValueError, "Foreign currency"):
            c.allocate(p, "client", None, None, None, D, undo=1)
        o.fx_move(p, "IN", "valuation", "2023-04-30", "85")
        self.assertEqual(self.report("2023-04-30")["profit_since_start"], "8380.00")
        self.assertEqual(self.report("2023-05-01")["profit_since_start"], "8080.00")
        with self.assertRaisesRegex(ValueError, "later"):
            o.fx_move(p, "IN", "early", D, "82", "20", "Bank")
        o.fx_move(p, "IN", "paid2", "2023-05-01", "79", "60", "Bank")
        self.assertEqual(self.report()["profit_since_start"], "8020.00")
        self.assertEqual(lb.statement(p, D, END, "Outstanding")[1], [])
        with self.assertRaisesRegex(ValueError, "linked"):
            documents.cancel(p, "IN", END, "reason")

    def test_fx_race(self):
        p = self.p
        o.fx_invoice(
            p, "IN", D, "Purchase", "Payables", "Purchases", "EUR", "100", "85.01"
        )
        with ThreadPoolExecutor(2) as pool:
            tasks = [
                pool.submit(o.fx_move, p, "IN", ref, D, "85.02", "70", "Bank")
                for ref in ("X", "Y")
            ]
        self.assertEqual(sum(t.exception() is None for t in tasks), 1)
        with b.transaction(p) as db:
            self.assertEqual(o.position(db, "IN")[1:3], (3000, 255030))

    def test_assets(self):
        p = self.p
        o.acquire(p, "A", D, "Server", "Bank", "1300", "100", "12")
        o.asset_move(p, "A", "P", "2023-10-01")
        with self.assertRaisesRegex(ValueError, "No additional"):
            o.asset_move(p, "A", "P2", "2023-10-01")
        self.assertEqual(o.assets(p, END)[0][-2:], ("700.00", "0.00"))
        o.asset_move(p, "A", "D", END, "Bank", "710")
        self.assertEqual(o.assets(p, END)[0][-2:], ("0.00", "0.00"))
        self.assertEqual(self.report()["profit_since_start"], "-590.00")
        o.plan(p, "Forecast", "F", "2024-04-05", "", "In", "30", "Customer promise")
        self.assertIn(
            ("Projection", "Cash after future assumptions", "-560.00"),
            o.analysis(p, D, END),
        )
        with self.assertRaisesRegex(ValueError, "disposed"):
            o.asset_move(p, "A", "X", END)

    def test_split(self):
        p = self.p
        with self.assertRaisesRegex(ValueError, "Close a financial"):
            o.split(p, "New")
        b.post(
            p,
            [
                dict(
                    ref="Sale",
                    date=D,
                    memo="invoice",
                    lines=[["Client", "Dr", "200"], ["Sales", "Cr", "200"]],
                )
            ],
        )
        with b.transaction(p) as db:
            plan = c.closing_plan(db)
        c.close_year(p, p.with_suffix(".lsbak"), "test passphrase", plan)
        raw = o.split(p, "Next")
        copy = p.with_name("copy")
        c.write_new(copy, raw, c.verify)
        self.assertEqual(b.report(copy, "2024-04-01")["assets"], "200.00")
        self.assertEqual(
            lb.statement(copy, "2024-04-01", "2024-04-01", "Outstanding")[1][0][-1],
            "200.00",
        )
        with self.assertRaisesRegex(ValueError, "different"):
            o.consolidate(p, p, END)
        summary = o.consolidate(
            p, copy, "2024-04-01", "Client", "Retained earnings", "100"
        )
        self.assertEqual(sum(int(r[-1].split(".")[0]) for r in summary), 0)
        self.assertEqual(self.report()["assets"], "200.00")

    def taxsetup(self):
        gst.registration(self.p, GST, D, "Regular")
        gst.rate(self.p, "9983", D, "18", "0", "sample rule")

    def args(
        self,
        ref="T",
        dt=D,
        kind="Taxable",
        amount="118",
        place="27",
        original="",
        recipient="",
    ):
        return (
            ref,
            dt,
            GST,
            "Client",
            recipient,
            place,
            "9983",
            kind,
            "Inclusive",
            amount,
            original,
            "",
        )

    def test_effective(self):
        self.taxsetup()
        a = self.args()
        first = gst.preview(self.p, *a)
        self.assertEqual(first["parts"], [10000, 900, 900, 0, 0])
        gst.save(self.p, a, first)
        gst.rate(self.p, "9983", "2023-05-01", "12", "0", "next")
        self.assertEqual(
            gst.preview(
                self.p, *self.args("other", "2023-05-01", amount="112", place="29")
            )["parts"],
            [10000, 0, 0, 1200, 0],
        )
        note = self.args("credit", "2023-05-02", "Credit note", "59", original="T")
        gst.save(self.p, note, gst.preview(self.p, *note))
        self.assertEqual(self.report()["income"], "50.00")
        self.assertEqual(self.report()["liabilities"], "9.00")
        with self.assertRaisesRegex(ValueError, "exceeds"):
            gst.preview(self.p, *self.args("C2", END, "Credit note", original="T"))
        self.assertEqual(len(self.report()["journal"]), 2)

    def test_preview_changed(self):
        self.taxsetup()
        args = self.args(dt=END)
        before = gst.preview(self.p, *args)
        gst.rate(self.p, "9983", "2023-07-01", "5", "1", "test")
        with self.assertRaisesRegex(ValueError, "changed"):
            gst.save(self.p, args, before)
        self.assertFalse(self.report()["journal"])

    def test_special(self):
        self.taxsetup()
        for category in (
            "Exempt",
            "Reverse charge",
            "SEZ without payment",
            "Export without payment",
        ):
            args = list(
                self.args(
                    category,
                    kind=category,
                    recipient=GST if category.startswith(("Reverse", "SEZ")) else "",
                    place="96" if category.startswith("Export") else "27",
                )
            )
            args[8] = "Exclusive"
            args[-1] = "Evidence"
            data = gst.preview(self.p, *args)
            self.assertEqual(data["parts"], [11800, 0, 0, 0, 0])
        args = self.args("Adv", kind="Advance")
        gst.save(self.p, args, gst.preview(self.p, *args), "Bank")
        self.assertEqual(self.report()["liabilities"], "118.00")
        self.assertEqual(self.report()["income"], "0.00")
        with self.assertRaisesRegex(ValueError, "checksum"):
            gst.registration(self.p, GST[:-1] + "0", D, "Regular")

    def test_apply_advance(self):
        self.taxsetup()
        args = self.args("A", kind="Advance", amount="59")
        gst.save(self.p, args, gst.preview(self.p, *args), "Bank")
        args = self.args()
        gst.save(self.p, args, gst.preview(self.p, *args))
        gst.apply_advance(self.p, "SET", D, "A", "T")
        self.assertEqual(self.report()["liabilities"], "18.00")
        self.assertEqual(lb.statement(self.p, D, END, "Outstanding")[1][0][-1], "59.00")
        with self.assertRaisesRegex(ValueError, "already"):
            gst.apply_advance(self.p, "SET2", D, "A", "T")
        with self.assertRaisesRegex(ValueError, "advance journal"):
            c.allocate(self.p, None, None, None, None, D, undo=1)

    def test_permissions(self):
        pw = "example password"
        c.user(self.p, "owner", "Owner", pw)
        c.user(self.p, "read", "Viewer", pw)
        c.login(self.p, "read", pw)
        with self.assertRaises(PermissionError):
            self.taxsetup()
        with self.assertRaises(PermissionError):
            o.project(self.p, "a", "b", "c")
