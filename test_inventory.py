import tempfile, unittest
from pathlib import Path
import books as b, local_books as lb, operations as op, inventory as i, compliance as c

D = "2026-04-01"
E = "2026-04-02"
F = "2026-04-03"
A = i.loc("Main", "A", "Available")
B = i.loc("Store", "B", "Available")


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name) / "Demo"
        lb.setup(self.p, "Demo", D)
        self.item("Raw", "FIFO", "12345")
        i.price(self.p, "raw", "retail", D, "1", "20")

    def item(self, k, method="FIFO", barcode="", tracking="Batch"):
        i.item(
            self.p,
            k,
            k,
            "Store",
            "General",
            "",
            barcode,
            "piece",
            "box",
            "10",
            method,
            "4",
            tracking,
        )

    def stock(self, end=F):
        with b.transaction(self.p) as db:
            state = i.Stock(db, end)
            for _, x, y in i.controls(db, state, end):
                self.assertEqual(x, y)
            return state

    def receive(self, ref="P", dt=D, k="raw", lot="l", qty="10", value="100", **kwargs):
        return i.move(
            self.p,
            ref,
            dt,
            "Receive",
            k,
            lot,
            qty,
            A,
            party="Payables",
            value=value,
            **kwargs
        )

    def sell(self, ref="S", dt=F, k="raw", lot="l", qty="3", loc=A, **kw):
        return i.move(
            self.p,
            ref,
            dt,
            "Sell",
            k,
            lot,
            qty,
            loc,
            party="Receivables",
            listing="Retail",
            **kw
        )

    def test_carton_and_tiers(self):
        self.receive(k="12345", qty="1", pack="Pack", freight="10")
        i.price(self.p, "raw", "Retail", E, "3", "19")
        i.price(self.p, "raw", "Retail", F, "3", "18")
        self.sell()
        state = self.stock()
        self.assertEqual(state.value("raw"), 7700)
        self.assertEqual(state.postings["s"]["sales"], -5400)
        self.assertEqual(self.stock(D).value("raw"), 11000)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.item("12345")
        with self.assertRaisesRegex(ValueError, "already"):
            self.sell()
        with self.assertRaisesRegex(ValueError, "free"):
            self.sell("S2", qty="8")
        with self.assertRaisesRegex(ValueError, "linked"):
            b.reverse(self.p, "S", "R", F, "test")

    def test_backdate(self):
        self.receive(dt=E)
        self.sell()
        self.receive("Late", qty="2", value="10")
        state = self.stock()
        self.assertEqual(state.value("raw"), 9000)
        self.assertEqual(self.stock(E).value("raw"), 11000)
        self.assertEqual(state.postings["s"]["cost of goods sold"], 2000)
        with b.transaction(self.p) as db:
            self.assertEqual(op.balances(db, F)["cost of goods sold"], 2000)
        b.lock(self.p, E)
        with self.assertRaisesRegex(ValueError, "locked"):
            self.receive("Earlier")

    def test_average(self):
        for method, k, expected in [
            ("Moving average", "ma", 15000),
            ("Batch average", "ba", 20000),
        ]:
            self.item(k, method)
            i.price(self.p, k, "Retail", D, "1", "20")
            self.receive(k + "1", k=k)
            self.receive(k + "2", k=k, lot="x", value="200")
            self.sell(k + "3", k=k, qty="10", lot="l")
            self.assertEqual(self.stock().value(k), expected)

    def test_reserve_transfer(self):
        self.receive()
        i.move(self.p, "Hold", D, "Reserve", "raw", "l", "9", A, party="Receivables")
        with self.assertRaisesRegex(ValueError, "free"):
            self.sell()
        self.sell(link="hold")
        i.move(self.p, "R", F, "Release", "raw", "l", "6", A, link="hold")
        for n, dest in enumerate(
            (
                i.loc("Road", "van", "Transit", "Carrier"),
                i.loc("Shop", "A", "Consignment", "Agent"),
                i.loc("Store", "A", "Quarantine"),
                B,
            )
        ):
            i.move(
                self.p,
                "X" + str(n),
                F,
                "Transfer",
                "raw",
                "l",
                "7",
                A if not n else old,
                target=dest,
            )
            old = dest
        self.sell("S2", loc=B)
        self.assertEqual(self.stock().value("raw"), 4000)

    def test_expiry(self):
        self.receive(expiry=E)
        with self.assertRaisesRegex(ValueError, "unexpired"):
            self.sell()
        self.sell(dt=E)
        i.move(
            self.p,
            "Q",
            F,
            "Transfer",
            "raw",
            "l",
            "7",
            A,
            target=i.loc("Main", "A", "Quarantine"),
        )
        self.assertEqual(self.stock().value("raw"), 7000)

    def test_custody(self):
        other = i.loc("Main", "A", "Customer owned", "Client")
        i.move(self.p, "IN", D, "Custody in", "raw", "l", "10", other)
        with self.assertRaises(ValueError):
            self.sell(loc=other)
        with self.assertRaises(ValueError):
            i.move(self.p, "U", F, "Transfer", "raw", "l", "2", other, target=B)
        i.move(self.p, "OUT", D, "Custody out", "raw", "l", "5", other)
        self.assertEqual(self.stock().value("raw"), 0)

    def test_serial_and_count(self):
        self.item("kit", tracking="Serial")
        self.receive(k="kit", qty="1")
        with self.assertRaisesRegex(ValueError, "serial"):
            self.receive("Other", k="kit", qty="1")
        self.receive("B")
        i.move(self.p, "ct", E, "Count", "raw", "l", "8", A, reason="breakage")
        self.assertEqual(self.stock().value("raw"), 8000)
        i.move(self.p, "ct2", F, "Count", "raw", "l", "9", A, value="5", reason="found")
        self.assertEqual(self.stock().value("raw"), 8500)

    def test_production(self):
        self.item("Product")
        self.item("Offcut")
        self.receive(dt=E)
        i.recipe(self.p, "Mix", "Product", "5", "raw=10")
        i.order(self.p, "Order", E, "Mix", "1")

        def finish():
            i.move(self.p, "Done", F, "Finish", "product", "l", "4", B, link="Order")

        with self.assertRaisesRegex(ValueError, "recipe"):
            finish()
        i.move(self.p, "Input", E, "Consume", "raw", "l", "10", A, link="Order")
        i.move(self.p, "Pay", E, "Overhead", value="20", link="Order")
        self.assertEqual(self.stock().jobs["order"]["cost"], 12000)
        i.move(
            self.p, "Waste", E, "Scrap", "Offcut", "s", "1", A, value="5", link="Order"
        )
        i.move(
            self.p,
            "Recover",
            E,
            "By-product",
            "Offcut",
            "x",
            "1",
            A,
            value="15",
            link="Order",
        )
        finish()
        self.assertEqual(self.stock().value("product"), 10000)
        self.receive("Later", D, lot="early", value="80")
        self.assertEqual(self.stock().value("product"), 8000)
        self.assertEqual(self.stock().jobs["order"]["cost"], 0)
        with self.assertRaisesRegex(ValueError, "closed"):
            i.move(self.p, "More", F, "Overhead", value="100", link="Order")

    def test_stale(self):
        self.receive()
        preview = self.sell(preview=True)
        i.price(self.p, "raw", "Retail", F, "1", "22")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.sell(confirmed=preview)
        self.assertEqual(len(self.stock().rows), 1)

    def test_due(self):
        self.receive()
        c.classify(self.p, "Payables", D, "Micro", "verified")
        c.classify(self.p, "Payables", E, "Small", "changed")
        c.due(self.p, "P", E, "terms")
        with b.transaction(self.p) as db:
            row = c.payables(db, F)[0]
            self.assertEqual((row[1], row[6]), ("Micro", 1))
            self.assertTrue(c.extract(db, D, F, "Voucher lines")[1])
            self.assertTrue(c.extract(db, D, "9999-12-31", "Edit history")[1])

    def test_evidence(self):
        file = self.p.with_suffix(".pdf")
        file.write_bytes(b"draft")

        def prior():
            with b.transaction(self.p) as db:
                return c.filings(db)["a"]

        def submit(status, old, file=None):
            c.evidence(self.p, "A", "", "", "note", file, old, status)

        c.evidence(self.p, "A", "Test", "April", "note", file)
        draft = prior()
        with self.assertRaises(ValueError):
            submit("Authorised", draft)
        submit("Reviewed", draft)
        with self.assertRaises(ValueError):
            submit("Withdrawn", draft)
        submit("Authorised", prior())
        with self.assertRaises(ValueError):
            submit("Signed externally", prior(), file)
        file.write_bytes(b"signed")
        submit("Signed externally", prior(), file)
        file.write_bytes(b"response")
        submit("Acknowledged externally", prior(), file)
        with b.transaction(self.p) as db:
            self.assertEqual(c.attachment(db, prior()["history"][-1]), b"response")

    def test_control_and_conflict(self):
        self.receive()
        with self.assertRaisesRegex(ValueError, "managed by Inventory"):
            b.post(
                self.p,
                [
                    dict(
                        date=E,
                        ref="manual",
                        memo="adjust",
                        lines=[("Stock control", "Dr", "1"), ("Bank", "Cr", "1")],
                    )
                ],
            )
        self.assertEqual(self.stock().value("raw"), 10000)

    def test_zero_rounding(self):
        self.receive(value="0.01")
        for count in range(10):
            self.sell("s" + str(count), qty="1")
        self.assertEqual(self.stock().value("raw"), 0)

    def test_changed_transfer(self):
        self.receive()
        args = (self.p, "Transfer", E, "Transfer", "raw", "l", "1", A)
        review = i.move(*args, target=B, preview=True)
        self.sell(dt=D)
        with self.assertRaisesRegex(ValueError, "changed"):
            i.move(*args, target=B, confirmed=review)

    def test_failure_rolls_back(self):
        self.receive(dt=E)
        self.sell()
        with self.assertRaisesRegex(ValueError, "free"):
            i.move(self.p, "X", E, "Transfer", "raw", "l", "9", A, target=B)
        self.assertEqual(len(self.stock().rows), 2)

    def test_group_trace(self):
        self.receive()
        self.sell()
        with b.transaction(self.p) as db:
            groups = c.extract(db, E, F, "Grouped balances")[1]
            self.assertIn(("asset", "Inventories", "100.00", "-30.00", "70.00"), groups)
            self.assertEqual(sum(round(float(x[-1]) * 100) for x in groups), 0)
