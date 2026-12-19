import tempfile, unittest
from pathlib import Path
import books as b, local_books as lb, commerce, documents, supply, operations as op
import tax_returns as gst, tax_documents as ed, withholding as wh

D = "2026-04-01"
M = D[:7]
G = "27AAPFU0939F1ZV"
T = "ABCD12345E"


class Tax(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = self.p = Path(folder.name) / "Test"
        lb.setup(p, "Demo", D)
        lb.add(p, "Client", "Customers")
        supply.registration(p, G, D, "Regular")
        supply.rate(p, "9983", D, "18", "0", "source")
        args = (
            "S-001",
            D,
            G,
            "Client",
            G,
            "27",
            "9983",
            "Taxable",
            "Exclusive",
            "1000",
            "",
            "",
        )
        supply.save(p, args, supply.preview(p, *args))

    def batch(self, source, amt="1000"):
        path = self.p.with_suffix(".csv")
        line = gst.EXAMPLE.replace("GSTR-1", source).replace("1000", amt)
        if source == "GSTR-3B":
            line = line.replace("S-001", "TOTAL")
        else:
            line = line.replace(",,", "," + G + ",")
        path.write_text(gst.HEADER + "\n" + line)
        return gst.parse(path)

    def test_amendment(self):
        p = self.p
        one = self.batch("GSTR-1", "950")
        self.assertTrue(gst.ingest(p, one))
        self.assertFalse(gst.ingest(p, one))
        with self.assertRaisesRegex(ValueError, "changed"):
            gst.ingest(p, self.batch("GSTR-1"))
        gst.ingest(p, self.batch("GSTR-1A"))
        gst.ingest(p, self.batch("GSTR-3B"))
        with b.transaction(p) as db:
            (r,) = gst.reconcile(db, G, M)
            self.assertEqual(r["status"], "Matched")
            self.assertTrue(r["change"])
            annual = gst.summary(db, G, M, True)
            self.assertIn(("FY 2026", "3B variance (1/12)", *(["0.00"] * 5)), annual)
            self.assertEqual(annual[2][2], "50.00")

    def test_bad_file(self):
        with self.assertRaisesRegex(ValueError, "Line 2.*Base"):
            self.batch("GSTR-1", "0.003")
        with self.assertRaisesRegex(ValueError, "Period"):
            gst.month("2026-13")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            self.batch(
                "GSTR-1", "1000,90,90,0,0\n" + gst.EXAMPLE.split(",1000")[0] + ",1000"
            )

    def test_inward(self):
        p = self.p
        for s in ("IMS", "Purchases", "GSTR-2B"):
            gst.ingest(p, self.batch(s))
        with b.transaction(p) as db:
            (item,) = gst.reconcile(db, G, M, True)
            old = gst.latest(db, G)[M, "IMS"]["ref"]
        with self.assertRaisesRegex(ValueError, "variances"):
            gst.review(p, G, M, item, "Reject", "Eligible", "check")
        gst.review(p, G, M, item, "Accept", "Eligible", "verified")
        gst.ingest(p, self.batch("IMS", "999"), old)
        with self.assertRaisesRegex(ValueError, "Evidence"):
            gst.review(p, G, M, item, "Accept", "Eligible", "verified")
        with b.transaction(p) as db:
            (row,) = gst.reconcile(db, G, M, True)
            self.assertEqual(row["eligibility"], "Unreviewed")
            self.assertEqual(
                db.execute("select count(*) from journal").fetchone()[0], 1
            )

    def job(self, name="a"):
        with b.transaction(self.p) as db:
            return ed.register(db)[name]

    def move(self, status, name="a", receipt=None):
        ed.transition(self.p, self.job(name), status, "Evidence", receipt)

    def test_simulation(self):
        p = self.p
        ed.prepare(p, "A", "S-001", "E-invoice", "Simulation", "Test")
        for s in ["Queued", "Rejected", "Queued", "Unknown"]:
            self.move(s)
        with self.assertRaisesRegex(ValueError, "resubmit"):
            self.move("Queued")
        with self.assertRaisesRegex(ValueError, "Already tracked"):
            ed.prepare(p, "B", "S-001", "E-invoice", "Simulation", "Test")
        self.move("Generated")
        self.assertTrue(self.job()["number"].startswith("SIM-"))
        ed.prepare(
            p,
            "W",
            "S-001",
            "E-way bill",
            "Simulation",
            "Goods",
            "MH01AA1234",
            "200",
            "400001",
        )
        with self.assertRaisesRegex(ValueError, "linked"):
            self.move("Cancellation pending")
        self.move("Discarded", "w")
        for s in ["Cancellation pending", "Cancellation unknown", "Cancelled"]:
            self.move(s)

    def test_receipt(self):
        ed.prepare(self.p, "A", "S-001", "E-invoice", "External review", "Test")
        self.move("Queued")
        receipt = dict(
            request="a",
            digest="wrong",
            status="Generated",
            number="1" * 64,
            acknowledgement="verified",
        )
        with self.assertRaisesRegex(ValueError, "digest"):
            self.move("Generated", receipt=receipt)
        receipt["digest"] = self.job()["digest"]
        self.move("Generated", receipt=receipt)
        self.assertEqual(self.job()["history"][-1]["receipt"], receipt)

    def test_deduction(self):
        p = self.p
        wh.rule(p, "R", "TDS", T, "393/1", D, "1000", "2", wh.MODES[0], "example")
        for i in ["1", "2"]:
            commerce.invoice(
                p,
                "Purchase",
                "P" + i,
                D,
                "Payables",
                "Purchases",
                "1000",
                "0",
                "0",
                "0",
                "memo",
            )
            args = ("W" + i, D, "R", "Payables", "ABCDE1234F", "P" + i, "1000")
            data = wh.preview(p, *args)
            self.assertEqual(data["tax_due"], 0 if i == "1" else 4000)
            wh.post(p, args, data)
        with self.assertRaisesRegex(ValueError, "threshold"):
            documents.cancel(p, "P1", D, "error")
        wh.adjust(p, "W2", "C", D, "38", "corrected")

        def deposit(ref, serial, amount):
            wh.pay(p, "W2", ref, D, "Bank", "0123456", serial, amount)

        deposit("A", "00001", "10")
        with self.assertRaisesRegex(ValueError, "already"):
            deposit("B", "00001", "10")
        with self.assertRaisesRegex(ValueError, "remains"):
            deposit("B", "00002", "29")
        deposit("B", "00002", "28")
        wh.certificate(p, "W2", "cert", D)
        with b.transaction(p) as db:
            self.assertEqual(wh.entries(db)["w2"]["paid"], 3800)
            self.assertEqual(len(wh.working_paper(db, "2026-Q1", T, "TDS")[1]), 2)

    def test_collection(self):
        self.assertEqual(wh.forms("TCS", "2026-03-31")[0], "27EQ")
        self.assertEqual(wh.quarter("2026-03-31"), "2025-Q4")
        wh.rule(self.p, "R", "TCS", T, "394/1", D, "500", "1", "Excess only", "example")
        args = ("W", D, "R", "Client", "ABCDE1234F", "S-001", "1000")
        data = wh.preview(self.p, *args)
        self.assertEqual(data["tax_due"], 500)
        with self.assertRaisesRegex(ValueError, "Preview"):
            wh.post(self.p, args, {})
        wh.post(self.p, args, data)
        with self.assertRaisesRegex(ValueError, "already"):
            wh.preview(self.p, "W2", *args[1:])

    def test_external_report(self):
        wh.rule(self.p, "R", "TCS", T, "394/1", D, "0", "1", "Per transaction", "test")
        args = ("W", D, "R", "Client", "ABCDE1234F", "S-001", "1000")
        wh.post(self.p, args, wh.preview(self.p, *args))
        group = ["2026-Q1", T, "TCS"]
        with b.transaction(self.p) as db:
            paper = wh.working_paper(db, *group)
        file = self.p.with_suffix(".txt")
        file.write_text("test report")
        wh.validation(self.p, group, paper, "test", "Errors", "ref", file)
        wh.adjust(self.p, "W", "fix", D, "11", "Example")
        with b.transaction(self.p) as db:
            self.assertEqual(
                wh.validation_history(db, group, wh.working_paper(db, *group))[0][4],
                "Figures changed",
            )
        with self.assertRaisesRegex(ValueError, "changed"):
            wh.validation(self.p, group, paper, "test", "Passed", "ref", file)
