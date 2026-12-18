import tempfile, unittest, io, hashlib, sqlite3
from pathlib import Path
from unittest.mock import patch
import books as b, local_books as lb, commerce, controls as c, documents as d, migration as m, updates as u

DATE = "2025-04-01"


class Documents(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.p = self.dir / "sample.lakeside"
        lb.setup(self.p, "Studio", DATE)
        self.addCleanup(c.logout, self.p)

    def order(self):
        d.new(
            self.p,
            "Sales order",
            "SO",
            DATE,
            "Receivables",
            "Studio hours",
            "10",
            "20.50",
        )

    def move(self, action, ref, n, source="SO", dt=DATE):
        d.fulfil(self.p, source, action, ref, dt, str(n), "Sales")

    def get(self, ref):
        with b.transaction(self.p) as db:
            return db.execute(
                "SELECT pdf FROM documents WHERE code=?", (b.key(ref),)
            ).fetchone()[0]

    def test_deliver_and_cancel(self):
        self.order()
        self.move("Deliver", "D1", 3)
        self.move("Invoice", "I1", 3)
        with self.assertRaisesRegex(ValueError, "allows 0"):
            self.move("Invoice", "I2", 1)
        self.move("Deliver", "D2", 7)
        self.move("Invoice", "I2", 4)
        self.move("Invoice", "I3", 3)
        with self.assertRaisesRegex(ValueError, "already invoiced"):
            d.cancel(self.p, "D2", DATE, "mistake")
        d.cancel(self.p, "I3", DATE, "duplicate")
        with b.transaction(self.p) as db:
            self.assertEqual(d.progress(db, "so"), (10000, 7000, 0))
        self.assertEqual(b.report(self.p, DATE)["income"], "143.50")
        self.move("Invoice", "I4", 3)
        self.assertEqual(b.report(self.p, DATE)["income"], "205.00")
        with self.assertRaisesRegex(ValueError, "cancelled"):
            d.cancel(self.p, "I3", DATE, "retry")

    def test_purchase(self):
        d.new(self.p, "Estimate", "E1", DATE, "Payables", "Paper", "1.5", "40")
        d.new(
            self.p, "Purchase order", "P", DATE, "Payables", "Paper", "1.5", "40", "e1"
        )
        with self.assertRaisesRegex(ValueError, "already"):
            d.new(
                self.p,
                "Purchase order",
                "P2",
                DATE,
                "Payables",
                "Paper",
                "1.5",
                "40",
                "e1",
            )
        d.fulfil(self.p, "P", "Deliver", "R", DATE, "1.5")
        d.fulfil(self.p, "P", "Invoice", "Bill", DATE, "1.5", "Purchases")
        d.fulfil(self.p, "Bill", "Return", "Debit", DATE, "0.5")
        self.assertEqual(b.report(self.p, DATE)["expenses"], "40.00")
        with self.assertRaisesRegex(ValueError, "allows 1"):
            d.fulfil(self.p, "Bill", "Return", "Debit2", DATE, "1.5")
        with self.assertRaisesRegex(ValueError, "linked"):
            d.cancel(self.p, "Bill", DATE, "mistake")

    def test_lock_and_backdate(self):
        self.order()
        self.move("Deliver", "D", 1, dt="2025-04-05")
        with self.assertRaisesRegex(ValueError, "activity"):
            self.move("Invoice", "I", 1)
        b.lock(self.p, "2025-04-05")
        with self.assertRaisesRegex(ValueError, "locked"):
            d.cancel(self.p, "D", "2025-04-05", "oops")

    def test_match_guard(self):
        self.order()
        self.move("Deliver", "D", 2)
        self.move("Invoice", "I", 2)
        payment = b.post(
            self.p,
            [
                dict(
                    ref="R",
                    date=DATE,
                    memo="paid",
                    lines=[["Bank", "Dr", "1"], ["Receivables", "Cr", "1"]],
                )
            ],
        )[0]
        c.allocate(self.p, "receivables", 1, payment, "1", DATE)
        with self.assertRaisesRegex(ValueError, "Undo"):
            d.cancel(self.p, "I", DATE, "typo")
        with self.assertRaisesRegex(ValueError, "Documents"):
            b.reverse(self.p, "I", "REV", DATE, "typo")

    def test_invalid(self):
        self.order()
        for qty in ["0", "-1", "nan", "0.1234", "0.001"]:
            with self.assertRaises(ValueError):
                self.move("Deliver", "D", qty)
        with self.assertRaisesRegex(ValueError, "already"):
            self.move("Deliver", "so", 1)
        with self.assertRaisesRegex(ValueError, "document"):
            b.post(
                self.p,
                [
                    dict(
                        ref="so",
                        date=DATE,
                        memo="test",
                        lines=[["Bank", "Dr", "1"], ["Capital", "Cr", "1"]],
                    )
                ],
            )

    def test_original(self):
        d.design(self.p, "Lake", "Indian", "English + Hindi", "QR", "Thank you")
        self.order()
        original = self.get("SO")
        self.assertTrue(original.startswith(b"%PDF"))
        d.design(self.p, "Clay", "International", "English", "Barcode", "Updated")
        self.assertEqual(self.get("SO"), original)
        self.assertEqual(d.number(123456789, "Indian"), "12,34,567.89")
        self.assertEqual(d.number(123456789, "International"), "1,234,567.89")
        with self.assertRaises(sqlite3.IntegrityError):
            with b.transaction(self.p, True) as db:
                db.execute("DELETE FROM documents")
        backup = self.dir / "snapshot"
        c.backup(self.p, backup, "test backup pass")
        self.p = self.dir / "copy"
        c.restore(backup, self.p, "test backup pass")
        self.assertEqual(self.get("SO"), original)

    def test_failed_render_rolls_back_invoice(self):
        d.design(self.p, "Lake", "Indian", "English", "Barcode", "Footer")
        with self.assertRaisesRegex(ValueError, "Code 128"):
            commerce.invoice(
                self.p,
                "Sales",
                "x" * 40,
                DATE,
                "Receivables",
                "Sales",
                "5",
                "0",
                "0",
                "0",
                "test",
            )
        self.assertFalse(b.report(self.p, DATE)["journal"])

    def test_migration(self):
        src = m.templates(self.dir)
        data, summary = m.preview(src, "Migrated", DATE, True)
        self.assertIn("1 open items", summary)
        with self.assertRaisesRegex(ValueError, "already exists"):
            c.write_new(self.p, data, c.verify)
        with (src / "vouchers.csv").open("a") as f:
            f.write(
                "02/04/2025,Receipt,R1,Paid,Bank,Dr,10\n02/04/2025,Receipt,R1,Paid,Client,Cr,10\n"
            )
        with self.assertRaisesRegex(ValueError, "R1"):
            m.preview(src, "New", DATE, True)
        with self.assertRaisesRegex(ValueError, "balances differ"):
            m.preview(src, "New", DATE, False)
        path = src / "ledgers.csv"
        path.write_text(
            path.read_text().replace(",80,", ",90,").replace(",20,", ",10,")
        )
        with (src / "matches.csv").open("a") as f:
            f.write("02/04/2025,Client,OB2,R1,10\n")
        data, summary = m.preview(src, "New", DATE, False)
        self.assertIn("1 matches", summary)
        self.assertIn("₹10.00", summary)
        c.write_new(self.dir / "new", data, c.verify)
        with (src / "vouchers.csv").open("a") as f:
            f.write("02/04/2025,Unknown,X1,Test,Bank,Dr,30\n")
        with self.assertRaisesRegex(ValueError, "X1"):
            m.preview(src, "New", DATE, False)

    def test_cache(self):
        blob = b"archive"
        info = ("3.9.1", "example", hashlib.sha256(blob).hexdigest(), len(blob))
        with patch.object(u, "ROOT", self.dir), patch.object(
            u, "fetch", side_effect=lambda url: io.BytesIO(blob)
        ) as get:
            path = u.cached_archive(info)
            u.cached_archive(info)
            self.assertEqual(get.call_count, 1)
            path.write_bytes(b"invalid")
            self.assertEqual(u.cached_archive(info).read_bytes(), blob)
            self.assertEqual(get.call_count, 2)
