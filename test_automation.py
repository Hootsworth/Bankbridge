from pathlib import Path
from datetime import date
import tempfile, unittest
import books as b, local_books as lb, controls, vouchers, import_centre as ic, book_automation as a, governance


class Automation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name) / "Demo"
        lb.setup(self.p, "Demo", "2026-01-01")

    def job(self, body, **options):
        f = self.p.with_suffix(".csv")
        f.write_text(body)
        return f, options

    def apply(self, job):
        token, _ = ic.process(self.p, [job])
        ic.process(self.p, [job], approval=token)

    def test_recurring(self):
        a.schedule(
            self.p, "Office", "2026-01-31", "Monthly", "Rent", "Bank", "100", "Payment"
        )
        self.assertEqual(a.prepare(self.p, date(2026, 3, 31)), 3)
        self.assertEqual(a.prepare(self.p, date(2026, 3, 31)), 0)
        drafts = vouchers.list_drafts(self.p)
        self.assertEqual(
            [x["date"] for x in drafts], ["2026-03-31", "2026-02-28", "2026-01-31"]
        )
        a.bulk(self.p, drafts, find="Office", replace="Studio")
        with self.assertRaises(ValueError):
            a.bulk(self.p, drafts, post=True)
        a.bulk(self.p, vouchers.list_drafts(self.p), post=True)
        a.stop(self.p, "Office")
        self.assertFalse(a.rules(self.p))
        rows = a.posted(self.p, "2026-01-01", "2026-12-31")
        self.assertEqual(len(rows), 3)
        a.correct(self.p, rows, "Move to cash", old="Bank", new="Cash")
        self.assertTrue(
            all(
                "Cash" in str(r["lines"])
                for r in a.posted(self.p, "2026-01-01", "2026-12-31")
            )
        )
        self.assertTrue(governance.verify_audit_chain(self.p)["valid"])

    def test_reconcile(self):
        lb.add(self.p, "Acme", "Customers")
        for v in ("30", "70"):
            lb.save(
                self.p,
                [
                    dict(
                        ref="inv" + v,
                        date="2026-02-01",
                        type="Sales",
                        memo="sale",
                        lines=[("Acme", "Dr", v), ("Sales", "Cr", v)],
                    )
                ],
            )
        job = self.job(
            "Date,Narration,Debit,Credit,Reference\n2026-02-02,NEFT Acme,,100,r1",
            bank="Bank",
        )
        job[1]["lines"] = a.suggest(self.p, "Bank", ic.parse(*job)["rows"])
        self.assertEqual(len(job[1]["lines"]["0"]["bills"]), 2)
        self.apply(job)
        with b.transaction(self.p) as db:
            self.assertFalse(controls.outstanding(db, "2026-03-01"))
        a.rollback(self.p, 1, "2026-02-03", "Wrong file")
        with b.transaction(self.p) as db:
            self.assertEqual(len(controls.outstanding(db, "2026-03-01")), 2)
            self.assertFalse(db.execute("SELECT * FROM cleared").fetchall())
        with self.assertRaises(ValueError):
            a.rollback(self.p, 1, "2026-02-03", "again")

    def test_existing(self):
        self.apply(
            self.job(
                "Date,Reference,Expense,PaidFrom,Amount\n2026-02-01,x,Rent,Bank,100"
            )
        )
        job = self.job(
            "Date,Narration,Debit,Credit,Reference\n2026-02-02,ABC,100,,other",
            bank="Bank",
        )
        job[1]["lines"] = a.suggest(self.p, "Bank", ic.parse(*job)["rows"])
        self.assertEqual(job[1]["lines"]["0"]["match"], "x")
        self.apply(job)
        with self.assertRaises(ValueError):
            a.rollback(self.p, 1, "2026-03-01", "cleared")
        a.rollback(self.p, 2, "2026-03-01", "undo match")
        a.rollback(self.p, 1, "2026-03-01", "undo expense")

    def test_learning(self):
        job = self.job(
            "Date,Narration,Debit,Credit,Reference\n2026-02-02,Office 1234,100,,a",
            bank="Bank",
            lines={"0": dict(counter="Rent", remember=True)},
        )
        self.apply(job)
        rows = ic.parse(*job)["rows"]
        rows[0].update(description="Office 4444", reference="other")
        self.assertEqual(a.suggest(self.p, "Bank", rows)["0"]["counter"], "Rent")

    def test_transfer(self):
        lb.add(self.p, "Second", "Bank accounts")
        header = "Date,Narration,Debit,Credit,Reference,Ledger\n"
        self.apply(
            self.job(header + "2026-02-03,Transfer,200,,One,Second", bank="Bank")
        )
        self.apply(
            self.job(header + "2026-02-03,Transfer,,200,Two,Bank", bank="Second")
        )
        with b.transaction(self.p) as db:
            self.assertEqual(
                db.execute("select count(*) from journal").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute("select count(*) from cleared").fetchone()[0], 2
            )

    def test_ambiguous(self):
        self.apply(
            self.job(
                "Date,Reference,Expense,PaidFrom,Amount\n2026-02-01,x,Rent,Bank,100\n2026-02-01,y,Rent,Bank,100"
            )
        )
        job = self.job(
            "Date,Narration,Debit,Credit,Reference\n2026-02-02,ABC,100,,other",
            bank="Bank",
        )
        self.assertNotIn(
            "match", a.suggest(self.p, "Bank", ic.parse(*job)["rows"])["0"]
        )
