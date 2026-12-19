import unittest, tempfile, io, hashlib, json, sys, platform
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
import commerce as co, books as b, controls as c, local_books as lb, updates as u

DT = "2024-04-01"


class Trade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = p = Path(tmp.name) / "demo"
        self.addCleanup(c.logout, p)
        lb.setup(p, "Demo", DT)
        lb.add(p, "Client", "Customers")
        lb.add(p, "Second", "Bank accounts")
        lb.add(p, "Gateway", "Other assets")

    def sale(self, ref="S", kind="Sales"):
        return co.invoice(
            self.p,
            kind,
            ref,
            DT,
            "Client",
            "Sales",
            "100",
            "5",
            "2",
            "-0.25",
            "service",
        )

    def test_terms(self):
        co.profile(self.p, "Client", "x", "a", "b", "10", "100", "10")
        self.assertEqual(self.sale(), 9675)
        with self.assertRaisesRegex(ValueError, "credit limit"):
            self.sale("S2")
        co.profile(self.p, "Client", "x", "a", "b", "20", "200", "15")
        self.assertEqual(
            co.ageing(self.p, "2024-04-21")[0][-4:], ("2024-04-11", 10, "96.75", "0.27")
        )
        self.sale("CR", "Credit Note")
        c.allocate(self.p, "client", 1, 2, "96.75", DT)
        self.assertEqual(co.ageing(self.p, DT), [])
        self.assertEqual(b.report(self.p, DT)["income"], "0.00")

    def test_transfer(self):
        r = dict(date=DT, reference="UTR1", description="internal", amount="-10.00")
        seq = co.clear(self.p, "Bank", r, "Second")
        with self.assertRaisesRegex(ValueError, "Already"):
            co.clear(self.p, "Bank", r, "Second")
        r.update(amount="10.00", date="2024-04-03")
        with self.assertRaisesRegex(ValueError, "Existing"):
            co.clear(self.p, "Second", r, "Bank")
        ref = b.report(self.p, DT)["journal"][0]["reference"]
        self.assertEqual(co.clear(self.p, "Second", r, existing=ref), seq)
        self.assertEqual(len(b.report(self.p, r["date"])["journal"]), 1)
        self.assertFalse(co.reconcile(self.p, "Second", DT, 0)[0][0][4])
        self.assertEqual(
            co.reconcile(self.p, "Second", r["date"], 1000)[0][0][4], r["date"]
        )
        b.lock(self.p, r["date"])
        with self.assertRaisesRegex(ValueError, "locked"):
            co.unmatch(self.p, "Second", ref)

    def test_split(self):
        r = dict(date=DT, reference="", description="platform receipt", amount="99.00")
        co.clear(self.p, "Bank", r, "Client", charge="1", fee_ledger="Rent")
        self.assertEqual(co.ageing(self.p, DT)[0][-2], "100.00")

    def test_bounce(self):
        self.sale()

        def cheq(a, dt=DT):
            co.cheque(self.p, a, "009", "Bank", "Client", dt, "40")

        cheq("Register")
        cheq("Deposit")
        c.allocate(self.p, "client", 1, 2, "40", DT)
        with self.assertRaisesRegex(ValueError, "Bounce"):
            b.reverse(
                self.p,
                b.report(self.p, DT)["journal"][1]["reference"],
                "undo",
                DT,
                "duplicate",
            )
        cheq("Bounce", "2024-04-05")
        self.assertEqual(co.ageing(self.p, DT)[0][-2], "56.75")
        self.assertEqual(co.ageing(self.p, "2024-04-05")[0][-2], "96.75")
        with self.assertRaises(ValueError):
            cheq("Bounce")
        self.assertEqual(b.report(self.p, "2024-04-05")["assets"], "96.75")

    def test_postdated(self):
        future = (date.today() + timedelta(days=1)).isoformat()
        co.cheque(self.p, "Register", "123", "Bank", "Client", future, "45")
        with self.assertRaisesRegex(ValueError, "Postdated"):
            co.cheque(self.p, "Deposit", "123", "Bank", "Client", future, "45")
        self.assertFalse(b.report(self.p, future)["journal"])

    def test_payout(self):
        def run(net):
            co.settle(
                self.p,
                "Demo",
                "P",
                DT,
                "Bank",
                "Gateway",
                "100",
                "2",
                "3",
                "4",
                "5",
                "6",
                net,
            )

        with self.assertRaisesRegex(ValueError, "Difference"):
            run("81")
        self.assertNotIn("Platform fees", lb.chart(self.p)[4])
        run("80")
        with self.assertRaisesRegex(ValueError, "already"):
            run("80")
        self.assertEqual(len(b.report(self.p, DT)["journal"]), 1)

    def test_csv(self):
        path = self.p.with_suffix(".csv")
        row = "Shop,S-001,01/04/2024,Bank,Gateway,100,2,3,4,5,6,80"
        path.write_text(co.PAYOUT_HEADER + "\n" + row)
        co.settle(self.p, *co.payouts(path)[0])
        self.assertEqual(len(b.report(self.p, DT)["journal"]), 1)
        path.write_text(co.PAYOUT_HEADER + "\n" + row.replace(",2,", ",bad,"))
        with self.assertRaisesRegex(ValueError, "line 2 · Fees"):
            co.payouts(path)

    def test_recovery(self):
        co.profile(self.p, "Client", "contact", "billing", "shipping", "10", "100", "9")
        self.sale()
        co.clear(
            self.p,
            "Bank",
            dict(date=DT, amount="50.00", reference="utr", description="receipt"),
            "Client",
        )
        target = self.p.with_suffix(".lsbak")
        copy = self.p.with_suffix(".restored")
        c.backup(self.p, target, "test backup key")
        c.restore(target, copy, "test backup key")
        self.assertEqual(co.ageing(copy, DT), co.ageing(self.p, DT))
        self.assertEqual(
            co.reconcile(copy, "Bank", DT, 5000), co.reconcile(self.p, "Bank", DT, 5000)
        )

    def test_simulator(self):
        pw = "test secret 1234"
        c.user(self.p, "a", "Owner", pw)
        c.user(self.p, "b", "Owner", pw)

        def sim(action):
            co.sandbox(
                self.p, action, "tx", "Bank", "Payables", "50", date.today().isoformat()
            )

        with self.assertRaisesRegex(ValueError, "expired"):
            sim("Create")
        sim("Grant")
        sim("Create")
        with self.assertRaisesRegex(ValueError, "different"):
            sim("Approve")
        c.login(self.p, "b", pw)
        sim("Approve")
        self.assertEqual(co.approved(self.p), co.approved(self.p))
        sim("Timeout")
        self.assertEqual(co.approved(self.p), [])
        with self.assertRaisesRegex(ValueError, "Unknown"):
            sim("Create")
        sim("Confirmed")
        sim("Confirmed")
        with self.assertRaises(ValueError):
            sim("Failed")
        self.assertEqual(len(co.feed(self.p)), 1)
        sim("Revoke")
        with self.assertRaisesRegex(ValueError, "consent"):
            co.feed(self.p)
        with self.assertRaisesRegex(ValueError, "expired"):
            sim("Confirmed")
        self.assertFalse(b.report(self.p, DT)["journal"])


class Updater(unittest.TestCase):
    def test_integrity(self):
        data = b"local fixture"
        with tempfile.TemporaryDirectory() as tmp:
            for i, (size, digest) in enumerate(
                [
                    (10, "a" * 64),
                    (len(data), "0" * 64),
                    (99, hashlib.sha256(data).hexdigest()),
                ]
            ):
                with self.assertRaises(ValueError):
                    u.download(io.BytesIO(data), Path(tmp) / str(i), digest, size)
            u.download(
                io.BytesIO(data),
                Path(tmp) / "valid",
                hashlib.sha256(data).hexdigest(),
                len(data),
            )

    def test_latest(self):
        name = u.asset(sys.platform, platform.machine())
        newer = f"{int(u.VERSION.split('.')[0]) + 1}.0.0"
        info = dict(
            tag_name=f"v{newer}",
            draft=False,
            prerelease=False,
            assets=[
                dict(
                    name=name,
                    digest="sha256:" + "a" * 64,
                    size=200,
                    browser_download_url=f"https://github.com/{u.REPO}/releases/download/v{newer}/{name}",
                )
            ],
        )
        with patch.object(
            u, "fetch", lambda url: io.BytesIO(json.dumps(info).encode())
        ):
            self.assertEqual(u.latest()[0], newer)
            info["assets"][0]["digest"] = None
            with self.assertRaisesRegex(ValueError, "blocked"):
                u.latest()
            info["prerelease"] = True
            self.assertIsNone(u.latest())
            info.update(prerelease=False, tag_name="v2.9.0")
            self.assertIsNone(u.latest())

    def test_platforms(self):
        for system, cpu in [
            ("win32", "AMD64"),
            ("darwin", "arm64"),
            ("darwin", "x86_64"),
            ("linux", "aarch64"),
            ("linux", "x86_64"),
        ]:
            self.assertTrue(u.asset(system, cpu).startswith("Lakeside-"))
        with self.assertRaises(ValueError):
            u.asset("linux", "i386")

    def test_restart_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            u, "ROOT", Path(tmp)
        ), patch.object(u, "launch") as mock:
            (u.ROOT / "active").write_text("old")
            mock.return_value.poll.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "startup"):
                u.activate(u.ROOT)
            self.assertEqual((u.ROOT / "active").read_text(), "old")
