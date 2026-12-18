import unittest, tempfile, sqlite3, json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import books as b


class Books(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.sqlite"
        self.rows = json.loads(
            Path(__file__).with_name("examples").joinpath("month.json").read_text()
        )
        b.create(self.path, "Studio", "2026-04-01")
        for name, group in [
            ("Bank", "asset"),
            ("Capital", "equity"),
            ("Receivables", "asset"),
            ("Services", "income"),
            ("Rent", "expense"),
        ]:
            b.account(self.path, name, group)

    def report(self, end="2026-04-30"):
        return b.report(self.path, end)

    def test_example(self):
        b.post(self.path, self.rows)
        r = self.report()
        self.assertEqual(
            (r["profit_since_start"], r["assets"], r["equity_including_profit"]),
            ("9000.00", "59000.00", "59000.00"),
        )
        self.assertEqual(self.report("2026-04-04")["profit_since_start"], "0.00")
        self.assertEqual(
            {
                a["account"]: a["debit"]
                for a in r["trial_balance"]
                if a["category"] == "asset"
            },
            {"Bank": "55000.00", "Receivables": "4000.00"},
        )

    def test_rollback(self):
        for lines in [
            [["Bank", "Dr", "1"], ["Rent", "Cr", "0.99"]],
            [["Bank", "Dr", "1"], ["Unknown", "Cr", "1"]],
            [["Bank", "Dr", "1"], ["BANK", "Cr", "1"]],
        ]:
            with self.assertRaises(ValueError):
                b.post(
                    self.path,
                    self.rows + [dict(self.rows[0], lines=lines, ref="extra")],
                )
            self.assertEqual(self.report()["journal"], [])

    def test_lock_and_reversal(self):
        b.post(self.path, self.rows)
        b.lock(self.path, "2026-04-30")
        with self.assertRaises(ValueError):
            b.reverse(self.path, "PAY-1", "REV", "2026-04-30", "Correction")
        with self.assertRaises(ValueError):
            b.lock(self.path, "2026-04-29")
        b.reverse(self.path, "PAY-1", "REV", "2026-05-01", "Correction")
        self.assertEqual(self.report()["profit_since_start"], "9000.00")
        self.assertEqual(self.report("2026-05-01")["profit_since_start"], "12000.00")
        with self.assertRaises(sqlite3.IntegrityError):
            b.reverse(self.path, "PAY-1", "REV2", "2026-05-02", "Again")

    def test_reference(self):
        ids = b.post(self.path, self.rows)
        self.assertEqual(b.post(self.path, self.rows), ids)
        with self.assertRaises(ValueError):
            b.post(self.path, [dict(self.rows[0], ref=" open-1 ", memo="Changed")])

    def test_simultaneous_replay(self):
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: b.post(self.path, self.rows), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(self.report()["journal"]), 4)

    def test_amounts(self):
        for val in [1.1, "0", "-5", "1e3", "0.001", "NaN"]:
            with self.assertRaises(ValueError):
                b.amount(val)
        self.assertEqual(b.amount("0.01"), 1)

    def test_database_isolation(self):
        other = self.path.with_name("other.sqlite")
        other.touch()
        with self.assertRaises(ValueError):
            b.account(other, "Cash", "asset")
        with self.assertRaises(FileExistsError):
            b.create(self.path, "Other", "2026-04-01")
        with self.assertRaises(sqlite3.IntegrityError):
            b.account(self.path, " BANK ", "asset")

    def test_no_in_place_change(self):
        b.post(self.path, self.rows)
        for stmt in ("DELETE FROM journal", "UPDATE journal SET memo='changed'"):
            with self.assertRaises(sqlite3.IntegrityError), b.transaction(
                self.path, True
            ) as db:
                db.execute(stmt)
