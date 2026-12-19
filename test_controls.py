from pathlib import Path
import tempfile, unittest, sqlite3
from concurrent.futures import ThreadPoolExecutor
import books as b, local_books as lb, controls as c

KEY = "demo password only"
DATE = "2023-04-01"
END = "2024-03-31"


class Controls(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "studio.lakeside"
        self.file = self.dir / "copy.lsbak"
        self.addCleanup(c.logout, self.path)
        lb.setup(self.path, "Demo", DATE)
        lb.add(self.path, "Retail", "Customers", True)
        lb.add(self.path, "Alex", "Retail")
        self.sale = self.entry("S", "Alex", "Sales", "100")
        self.pay = self.entry("R", "Bank", "Alex", "80", "2023-05-01")

    def entry(self, ref, dr, cr, value, dt=DATE):
        return b.post(
            self.path,
            [
                dict(
                    ref=ref,
                    date=dt,
                    memo=ref,
                    lines=[[dr, "Dr", value], [cr, "Cr", value]],
                )
            ],
        )[0]

    def items(self, end=END):
        with b.transaction(self.path) as db:
            return c.outstanding(db, end)

    def match(self, n="30", dt=END):
        return c.allocate(self.path, "alex", self.sale, self.pay, n, dt)

    def plan(self):
        with b.transaction(self.path) as db:
            return c.closing_plan(db)

    def test_history_and_split(self):
        second = self.entry("S2", "Alex", "Sales", "50")
        i = self.match()
        c.allocate(self.path, "alex", second, self.pay, "50", END)
        self.assertEqual(self.items()["alex", self.sale][-1], 7000)
        self.assertEqual(len(self.items()), 1)
        self.assertEqual(len(self.items("2023-05-01")), 3)
        with self.assertRaisesRegex(ValueError, "Undo allocations"):
            b.reverse(self.path, "s", "rev", END, "error")
        c.allocate(self.path, None, None, None, None, END, i)
        with self.assertRaisesRegex(ValueError, "already"):
            c.allocate(self.path, None, None, None, None, END, i)
        b.reverse(self.path, "s", "rev", END, "error")
        self.assertEqual(list(self.items()), [("alex", self.pay)])
        self.assertEqual(self.items()["alex", self.pay][-1], 3000)

    def test_supplier(self):
        a = self.entry("P", "Purchases", "Payables", "1.25")
        p = self.entry("P1", "Payables", "Bank", "2")
        c.allocate(self.path, "payables", a, p, "1.25", END)
        self.assertEqual(self.items()["payables", p][-1], 75)
        self.assertEqual(len(lb.statement(self.path, DATE, END, "Outstanding")[1]), 3)

    def test_bad_match(self):
        with self.assertRaisesRegex(ValueError, "80.00"):
            self.match("81")
        with self.assertRaisesRegex(ValueError, "2023-05-01"):
            self.match("1", DATE)
        with self.assertRaisesRegex(ValueError, "same ledger"):
            c.allocate(self.path, "alex", self.sale, self.sale, "1", END)
        self.match()
        with self.assertRaisesRegex(ValueError, "changed"):
            c.allocate(
                self.path, "alex", self.sale, self.pay, "1", END, expected=(10000, 8000)
            )
        with self.assertRaisesRegex(ValueError, "activity"):
            self.match("1", "2023-06-01")

    def test_race(self):
        with ThreadPoolExecutor(2) as pool:
            tasks = [pool.submit(self.match, "60") for _ in range(2)]
        self.assertEqual(sum(t.exception() is None for t in tasks), 1)
        self.assertEqual(self.items()["alex", self.pay][-1], 2000)

    def test_roles(self):
        with self.assertRaisesRegex(ValueError, "Owner"):
            c.user(self.path, "v", "Viewer", KEY)
        c.user(self.path, "A", "Owner", KEY)
        c.user(self.path, "B", "Bookkeeper", KEY)
        c.user(self.path, "V", "Viewer", KEY)
        with self.assertRaisesRegex(ValueError, "own"):
            c.user(self.path, "A", "Disabled", "")
        c.logout(self.path)
        with self.assertRaises(c.SignInRequired):
            lb.chart(self.path)
        with self.assertRaises(c.SignInRequired):
            c.login(self.path, "A", "wrong")
        c.login(self.path, "V", KEY)
        self.assertEqual(lb.chart(self.path)[0], "Demo")
        with self.assertRaises(PermissionError):
            self.match()
        with self.assertRaises(PermissionError):
            lb.add(self.path, "Test", "Customers")
        c.login(self.path, "B", KEY)
        self.match()
        with self.assertRaises(PermissionError):
            b.lock(self.path, END)
        with self.assertRaises(PermissionError):
            c.backup(self.path, self.file, KEY)
        c.login(self.path, "A", KEY)
        c.user(self.path, "B", "Disabled", "")
        with self.assertRaises(c.SignInRequired):
            c.login(self.path, "B", KEY)

    def test_lock(self):
        c.period(self.path, END, "review")
        with self.assertRaisesRegex(ValueError, "locked"):
            self.match()
        c.period(self.path, "", "correction")
        self.match()
        with self.assertRaises(sqlite3.IntegrityError):
            with b.transaction(self.path, True) as db:
                db.execute("DELETE FROM events")

    def test_backup(self):
        self.match()
        c.backup(self.path, self.file, KEY)
        target = self.dir / "restored"
        with self.assertRaisesRegex(ValueError, "password"):
            c.restore(self.file, target, "bad")
        self.assertFalse(target.exists())
        c.restore(self.file, target, KEY)
        self.assertEqual(b.report(target, END), b.report(self.path, END))
        with b.transaction(target) as db:
            self.assertEqual(c.outstanding(db, END), self.items())
        with self.assertRaisesRegex(ValueError, "already exists"):
            c.restore(self.file, target, KEY)
        self.file.write_bytes(self.file.read_bytes()[:-4])
        with self.assertRaisesRegex(ValueError, "damaged"):
            c.restore(self.file, target, KEY)

    def test_year(self):
        before = lb.statement(self.path, DATE, END, "Profit & loss")
        plan = self.plan()
        self.assertEqual(plan[:2], (END, 10000))
        c.close_year(self.path, self.file, KEY, plan)
        self.assertEqual(lb.statement(self.path, DATE, END, "Profit & loss"), before)
        self.assertEqual(self.plan()[1], 0)
        self.assertEqual(len(self.items()), 2)
        r = b.report(self.path, END)
        self.assertEqual(r["equity_including_profit"], "100.00")
        self.assertEqual(r["profit_since_start"], "100.00")
        with self.assertRaisesRegex(ValueError, "closed"):
            c.period(self.path, "", "reason")
        with self.assertRaisesRegex(ValueError, "final"):
            b.reverse(
                self.path, r["journal"][-1]["reference"], "REV", "2024-05-01", "oops"
            )
        with self.assertRaisesRegex(ValueError, "locked"):
            self.match()
        target = self.dir / "rollback"
        c.restore(self.file, target, KEY)
        self.assertIsNone(b.report(target, END)["locked_through"])

    def test_loss_and_conflicts(self):
        plan = self.plan()
        self.entry("expense", "Rent", "Bank", "130")
        with self.assertRaisesRegex(ValueError, "changed"):
            c.close_year(self.path, self.file, KEY, plan)
        self.file.touch()
        with self.assertRaisesRegex(ValueError, "already exists"):
            c.close_year(self.path, self.file, KEY, self.plan())
        self.assertIsNone(lb.chart(self.path)[2])
        self.assertEqual(self.plan()[1], -3000)
        c.close_year(self.path, self.dir / "other", KEY, self.plan())
        self.assertEqual(b.report(self.path, END)["equity_including_profit"], "-30.00")
        self.assertEqual(self.plan()[1], 0)

    def test_upgrade(self):
        path = self.dir / "old"
        b.create(path, "Old", DATE)
        self.assertEqual(lb.chart(path)[0], "Old")
        with b.transaction(path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)
