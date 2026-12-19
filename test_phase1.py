"""Comprehensive Phase 1 tests covering Stage A (A1-A8) and all 15 accounting & integrity features."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import accounting_bridge as bridge
import books as b
import commerce as co
import compliance
import controls as ctl
import documents as docs
import engine as e
import governance
import local_books as lb
import migrations
import operations as op
import registers as reg
import statement
import vouchers
import withholding as wh

D = "2025-04-01"
END = "2026-03-31"
KEY = "secure owner password 123"


def entry(kind, ref, dr, cr, amount="100", dt=D, memo="Entry"):
    return dict(
        type=kind,
        date=dt,
        ref=ref,
        memo=memo,
        lines=[[dr, "Dr", amount], [cr, "Cr", amount]],
    )


class Phase1Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.p = self.dir / "company.lakeside"
        self.addCleanup(ctl.logout, self.p)
        lb.setup(self.p, "Acme Services", D)

    def test_a1_a2_offline_company_switching_and_replay(self):
        """A1 & A2: Offline multi-company create/switch/reopen with zero network access."""
        p2 = self.dir / "second.lakeside"
        self.addCleanup(ctl.logout, p2)
        with patch.object(
            socket,
            "create_connection",
            side_effect=AssertionError("Network access forbidden in Books mode!"),
        ):
            lb.setup(p2, "Beta Corp", D)
            sample = json.loads(
                Path(__file__).with_name("examples").joinpath("month.json").read_text()
            )
            # Run sample twice on fresh book
            s_path = self.dir / "sample.lakeside"
            b.create(s_path, "Studio", "2026-04-01")
            for name, grp in [
                ("Bank", "asset"),
                ("Capital", "equity"),
                ("Receivables", "asset"),
                ("Services", "income"),
                ("Rent", "expense"),
            ]:
                b.account(s_path, name, grp)
            b.post(s_path, sample)
            b.post(s_path, sample)
            rep = b.report(s_path, "2026-04-30")
            self.assertEqual(len(rep["journal"]), 4)
            self.assertEqual(rep["profit_since_start"], "9000.00")

            # Verify company isolation
            lb.save(self.p, [entry("Sales", "S1", "Receivables", "Sales", "500")])
            lb.save(p2, [entry("Sales", "S1", "Receivables", "Sales", "900")])
            self.assertEqual(b.report(self.p, END)["income"], "500.00")
            self.assertEqual(b.report(p2, END)["income"], "900.00")

    def test_a3_permanent_ids_rename_alias_archive_opening(self):
        """A3: Permanent ledger IDs, safe rename, old-name reuse, aliases, archival, opening suspense."""
        lb.add(self.p, "Old Client", "Customers")
        with b.transaction(self.p) as db:
            info_before = b.account_info(db, "Old Client")
        orig_lid = info_before["ledger_id"]
        orig_code = info_before["code"]
        self.assertTrue(orig_lid.startswith("LDG-"))

        lb.save(self.p, [entry("Sales", "INV-1", "Old Client", "Sales", "1000")])
        with b.transaction(self.p) as db:
            raw_before = db.execute(
                "SELECT lines FROM journal WHERE ref='inv-1'"
            ).fetchone()[0]

        # Rename without keeping alias -> old name can be reused by a BRAND NEW ledger
        info_after = b.rename_account(
            self.p, "Old Client", "Renamed Client", "Legal name change", keep_alias=False
        )
        self.assertEqual(info_after["ledger_id"], orig_lid)
        self.assertEqual(info_after["code"], orig_code)
        self.assertEqual(info_after["name"], "Renamed Client")

        with b.transaction(self.p) as db:
            raw_after = db.execute(
                "SELECT lines FROM journal WHERE ref='inv-1'"
            ).fetchone()[0]
        self.assertEqual(raw_before, raw_after)

        # Report shows new display name with historical balance intact
        _cols, rows, summary = lb.statement(
            self.p, D, END, "Ledger statement", "Renamed Client"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][3], "Renamed Client")
        self.assertIn("1000.00 Dr", summary)

        # Creating a brand new ledger with the old name gets a distinct permanent ID and code
        lb.add(self.p, "Old Client", "Customers")
        with b.transaction(self.p) as db:
            new_info = b.account_info(db, "Old Client")
        self.assertNotEqual(new_info["ledger_id"], orig_lid)
        self.assertNotEqual(new_info["code"], orig_code)

        # Add alias and post using alias
        b.add_alias(self.p, "Renamed Client", "RC Corp")
        lb.save(self.p, [entry("Receipt", "REC-1", "Bank", "RC Corp", "400")])
        with b.transaction(self.p) as db:
            self.assertEqual(
                b.resolve_account(db, "RC Corp"), orig_code
            )
            self.assertEqual(
                b.resolve_account(db, orig_lid), orig_code
            )
        # Outstanding and ageing still work after rename
        age_rows = co.ageing(self.p, END, party="Renamed Client")
        self.assertEqual(len(age_rows), 2)
        ctl.allocate(self.p, "Renamed Client", 1, 2, "400", D)
        self.assertEqual(co.ageing(self.p, END, party="Renamed Client")[0][-2], "600.00")

        # Downstream compliance extract displays current display name
        with b.transaction(self.p) as db:
            _c, vlines = compliance.extract(db, D, END, "Voucher lines")
        self.assertTrue(any(r[3] == "Renamed Client" for r in vlines))

        # Downstream documents & party profile still work after rename
        co.profile(self.p, "Renamed Client", "a@b.test", "Addr 1", "Addr 2", "15", "0", "0")
        co.invoice(
            self.p, "Sales", "INV-DOC", D, "Renamed Client", "Sales", "200", "0", "0", "0", "svc"
        )
        with b.transaction(self.p) as db:
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM documents WHERE code='inv-doc'").fetchone()
            )

        # Archive blocks new postings, preserves historical report, allows unarchive
        b.archive_account(self.p, "Old Client", "Inactive customer")
        with self.assertRaisesRegex(ValueError, "archived"):
            lb.save(self.p, [entry("Sales", "INV-ARCH", "Old Client", "Sales", "50")])
        b.unarchive_account(self.p, "Old Client", "Reactivated")
        lb.save(self.p, [entry("Sales", "INV-ARCH", "Old Client", "Sales", "50")])

        # Opening balance difference of ₹0.01 blocked & suspense review works
        with self.assertRaisesRegex(ValueError, "0.01"):
            lb.save(
                self.p,
                [
                    dict(
                        type="Opening",
                        date=D,
                        ref="OB-BAD",
                        memo="Unbalanced",
                        lines=[["Bank", "Dr", "100.00"], ["Capital", "Cr", "99.99"]],
                    )
                ],
            )
        lb.add(self.p, "Opening Suspense", "Capital")
        lb.save(
            self.p,
            [entry("Opening", "OB-1", "Bank", "Opening Suspense", "100.00")],
        )
        rev = lb.opening_review(self.p)
        self.assertTrue(rev["balanced"])
        self.assertEqual(rev["suspense_ledgers"][0][0], "Opening Suspense")

    def test_a4_custom_types_concurrent_series_drafts_postdated_autorev_dup(self):
        """A4: Custom types, concurrent numbering, drafts/optional/postdated/auto-reverse, duplication."""
        vouchers.create_type(self.p, "Office Expense", "Payment", description="Petty cash")
        vouchers.create_series(
            self.p, "OfficeSeries", "Office Expense", "OFF-", suffix="/25", width=4, start_at=1
        )

        def save_one(i):
            return lb.save(
                self.p,
                [
                    dict(
                        type="Office Expense",
                        date=D,
                        ref="AUTO",
                        memo=f"Expense {i}",
                        lines=[["Rent", "Dr", "10"], ["Bank", "Cr", "10"]],
                    )
                ],
            )[0]

        with ThreadPoolExecutor(8) as pool:
            seqs = list(pool.map(save_one, range(16)))
        self.assertEqual(len(set(seqs)), 16)
        with b.transaction(self.p) as db:
            refs = [
                r[0]
                for r in db.execute(
                    "SELECT ref FROM journal ORDER BY seq"
                ).fetchall()
            ]
        self.assertEqual(len(set(refs)), 16)
        self.assertIn("off-0001/25", refs)
        self.assertIn("off-0016/25", refs)

        # Draft & Optional stay out of current totals
        d_id = vouchers.save_draft(
            self.p,
            dict(
                type="Journal",
                date=D,
                ref="DR-1",
                memo="Incomplete draft",
                lines=[["Rent", "Dr", "500"]],
            ),
            status="Draft",
        )
        o_id = vouchers.save_draft(
            self.p, entry("Sales", "OPT-1", "Receivables", "Sales", "750"), status="Optional"
        )
        self.assertEqual(b.report(self.p, END)["income"], "0.00")

        # Promote Optional draft
        vouchers.post_draft(self.p, o_id)
        self.assertEqual(b.report(self.p, END)["income"], "750.00")
        vouchers.cancel_draft(self.p, d_id, "Not needed")

        # Postdated stays out of current totals until post_due(as_of=...)
        future = "2026-01-15"
        vouchers.schedule_postdated(
            self.p,
            entry("Sales", "PD-1", "Receivables", "Sales", "250", dt=future),
            future,
            auto_reverse_date="2026-01-16",
            as_of="2025-12-01",
        )
        self.assertEqual(b.report(self.p, "2026-01-15")["income"], "750.00")
        res1 = vouchers.post_due(self.p, as_of="2026-01-15")
        self.assertEqual(len(res1["posted_postdated"]), 1)
        self.assertEqual(len(res1["posted_reversals"]), 0)
        self.assertEqual(b.report(self.p, "2026-01-15")["income"], "1000.00")
        res2 = vouchers.post_due(self.p, as_of="2026-01-16")
        self.assertEqual(len(res2["posted_reversals"]), 1)
        self.assertEqual(b.report(self.p, "2026-01-16")["income"], "750.00")
        # Idempotent re-run
        res3 = vouchers.post_due(self.p, as_of="2026-01-16")
        self.assertEqual(res3["posted_postdated"], [])
        self.assertEqual(res3["posted_reversals"], [])

        # Direct auto-reversing entry
        vouchers.post_auto_reversing(
            self.p,
            entry("Journal", "ACCR-1", "Rent", "Payables", "300", dt="2025-05-31"),
            "2025-06-01",
        )
        self.assertEqual(b.report(self.p, "2025-05-31")["expenses"], "460.00")
        vouchers.post_due(self.p, as_of="2025-06-01")
        self.assertEqual(b.report(self.p, "2025-06-01")["expenses"], "160.00")

        # Duplicate voucher (as draft and posted)
        dup_draft_id = vouchers.duplicate(
            self.p, "OPT-1", "2025-06-15", new_ref="OPT-DUP-D", as_draft=True
        )
        self.assertEqual(
            vouchers.list_drafts(self.p, status="Draft")[0]["id"], dup_draft_id
        )
        vouchers.duplicate(self.p, "OPT-1", "2025-06-15", new_ref="OPT-DUP")
        self.assertEqual(b.report(self.p, "2025-06-30")["income"], "1500.00")

    def test_a5_comparative_reports_and_drilldown(self):
        """A5: Comparative P&L/BS/TB across year boundary, prior loss, zero period, and full drill-down."""
        # Year 1 (2025-26): loss of ₹200
        lb.save(
            self.p,
            [
                entry("Opening", "OB", "Bank", "Capital", "1000", dt="2025-04-01"),
                entry("Sales", "S25", "Receivables", "Sales", "300", dt="2025-05-01"),
                entry("Payment", "E25", "Rent", "Bank", "500", dt="2025-06-01"),
            ],
        )
        # Year 2 (2026-27): profit of ₹400
        lb.save(
            self.p,
            [
                entry("Sales", "S26", "Receivables", "Sales", "600", dt="2026-05-01"),
                entry("Payment", "E26", "Rent", "Bank", "200", dt="2026-06-01"),
            ],
        )
        # Document linked voucher
        co.invoice(
            self.p, "Sales", "DOC-INV", "2026-07-01", "Receivables", "Sales", "100", "0", "0", "0", "Design"
        )

        cols, rows, summary = lb.comparative(
            self.p, "2026-04-01", "2027-03-31", "2025-04-01", "2026-03-31", "Profit & loss"
        )
        self.assertIn("Current ₹500.00", summary)
        self.assertIn("Prior ₹-200.00", summary)
        self.assertIn("Change ₹700.00", summary)

        # Balance sheet comparative
        _c, bs_rows, bs_sum = lb.comparative(
            self.p, "2026-04-01", "2027-03-31", "2025-04-01", "2026-03-31", "Balance sheet"
        )
        self.assertTrue(any(r[1] == "Cumulative earnings" for r in bs_rows))
        self.assertIn("Assets", bs_sum)

        # Trial balance comparative with zero-activity period
        _c, tb_rows, _tb_sum = lb.comparative(
            self.p, "2027-04-01", "2027-04-30", "2025-04-01", "2026-03-31", "Trial balance"
        )
        self.assertTrue(tb_rows)

        # Drill down from Balance sheet Cumulative earnings -> group -> Ledger -> Voucher -> Document
        cum = lb.drilldown(self.p, "Balance sheet", "Cumulative earnings", "2026-04-01", "2027-03-31")
        self.assertEqual(cum["kind"], "group")
        self.assertTrue(any(r[1] == "Sales" for r in cum["rows"]))

        tb_tot = lb.drilldown(self.p, "Trial balance", "Total", "2026-04-01", "2027-03-31")
        self.assertEqual(tb_tot["kind"], "daybook")

        vinfo = lb.drilldown(self.p, "Day book", "DOC-INV", "2026-04-01", "2027-03-31")
        self.assertEqual(vinfo["kind"], "voucher")
        self.assertEqual(len(vinfo["documents"]), 1)
        self.assertEqual(vinfo["documents"][0]["ref"], "DOC-INV")

    def test_a6_audit_chain_signature_approvals_reconstruction(self):
        """A6: Tamper-evident chain, Ed25519 signed export, maker-checker approvals, prior report."""
        ctl.user(self.p, "owner1", "Owner", KEY)
        ctl.user(self.p, "owner2", "Owner", KEY)
        ctl.user(self.p, "clerk", "Bookkeeper", KEY)

        ctl.login(self.p, "owner1", KEY)
        lb.save(self.p, [entry("Sales", "S1", "Receivables", "Sales", "1000")])
        lb.save(self.p, [entry("Payment", "E1", "Rent", "Bank", "250")])
        ctl.period(self.p, END, "Month close")

        # Audit chain valid & Ed25519 signed export verifies
        state = governance.verify_audit_chain(self.p)
        self.assertTrue(state["valid"])
        signed_path = self.dir / "audit.json"
        bundle = governance.export_signed_audit(self.p, signed_path)
        res = governance.verify_signed_audit(signed_path)
        self.assertTrue(res["valid"])

        # 1-byte tampering detected on signed export
        tampered = json.loads(signed_path.read_text(encoding="utf-8"))
        tampered["payload"]["events"][0]["detail"] += "!"
        with self.assertRaisesRegex(ValueError, "signature|modified"):
            governance.verify_signed_audit(tampered)

        # Clerk cannot unlock period or approve own/any request
        ctl.login(self.p, "clerk", KEY)
        with self.assertRaises(PermissionError):
            ctl.period(self.p, "", "Sneaky unlock")
        req_unlock = governance.request_approval(
            self.p, "Period unlock", "open", {"through": ""}, "Need correction"
        )
        with self.assertRaises(PermissionError):
            governance.decide_approval(self.p, req_unlock, "Approved", "Self approve")

        # Owner1 cannot approve own request
        ctl.login(self.p, "owner1", KEY)
        req_rev = governance.request_approval(
            self.p,
            "Reverse voucher",
            "E1",
            {"original": "E1", "ref": "REV-E1", "date": "2026-04-01", "reason": "Duplicate"},
            "Reverse E1",
        )
        with self.assertRaises(PermissionError):
            governance.decide_approval(self.p, req_rev, "Approved", "Self")

        # Independent Owner2 approves both atomically
        ctl.login(self.p, "owner2", KEY)
        governance.decide_approval(self.p, req_unlock, "Approved", "Verified reason")
        governance.decide_approval(self.p, req_rev, "Approved", "Verified duplicate")
        self.assertIsNone(lb.chart(self.p)[2])
        self.assertEqual(b.report(self.p, "2026-04-01")["profit_since_start"], "1000.00")

        # Reconstruct prior report before reversal
        recon = governance.reconstruct_report(self.p, "2026-04-01", before_ref="REV-E1")
        self.assertEqual(recon["prior"]["profit_since_start"], "750.00")
        self.assertEqual(recon["current"]["profit_since_start"], "1000.00")
        self.assertTrue(any(d["account"] == "Rent" for d in recon["differences"]))

        # Tamper-evident chain detects direct DB mutation on events (triggers dropped on copy)
        copy = self.dir / "tampered.lakeside"
        self.addCleanup(ctl.logout, copy)
        copy.write_bytes(self.p.read_bytes())
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("DROP TRIGGER keep_events_UPDATE")
            db.execute("UPDATE events SET detail='Forged' WHERE id=1")
        ctl.login(copy, "owner2", KEY)
        tamper_state = governance.verify_audit_chain(copy)
        self.assertFalse(tamper_state["valid"])
        with self.assertRaisesRegex(ValueError, "Audit history integrity check failed"):
            ctl.verify(copy)

    def test_a7_recovery_codes_interrupted_upgrade_rollback_disk_full(self):
        """A7: Backup & access recovery codes, interrupted upgrade, v3->v2 rollback, disk-full safety."""
        lb.save(self.p, [entry("Sales", "S1", "Receivables", "Sales", "350")])

        # Backup with recovery codes
        bak = self.dir / "backup.lsbak"
        codes = ctl.backup(self.p, bak, KEY, recovery_count=4)
        self.assertEqual(len(codes), 4)

        r1 = self.dir / "restored_pw.lakeside"
        r2 = self.dir / "restored_code.lakeside"
        ctl.restore(bak, r1, KEY)
        ctl.restore(bak, r2, codes[2])
        self.assertEqual(b.report(r1, END)["income"], "350.00")
        self.assertEqual(b.report(r2, END)["income"], "350.00")
        with self.assertRaisesRegex(ValueError, "Incorrect backup password"):
            ctl.restore(bak, self.dir / "bad.lakeside", "XXXX-XXXX-XXXX-XXXX")

        # Owner access recovery codes (single-use offline reset)
        ctl.user(self.p, "boss", "Owner", KEY)
        acc_codes = governance.generate_recovery_codes(self.p, 3)
        ctl.logout(self.p)
        new_pw = "brand new owner pass 456"
        governance.recover_owner_access(self.p, "boss", acc_codes[0], new_pw)
        ctl.logout(self.p)
        ctl.login(self.p, "boss", new_pw)
        # Reusing the same code fails
        with self.assertRaises(PermissionError):
            governance.recover_owner_access(self.p, "boss", acc_codes[0], "another pass 789")

        # Interrupted v2 -> v3 upgrade rolls back cleanly inside transaction
        v2_file = self.dir / "v2.lakeside"
        b.create(v2_file, "Legacy", D)
        with closing(sqlite3.connect(v2_file)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            migrations.upgrade(db, target=2)
        with self.assertRaisesRegex(RuntimeError, "Power loss"):
            with closing(sqlite3.connect(v2_file)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                migrations.upgrade(
                    db,
                    target=3,
                    fail_hook=lambda: (_ for _ in ()).throw(RuntimeError("Power loss")),
                )
        with closing(sqlite3.connect(v2_file)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ledger_meta'"
                ).fetchone()
            )

        # Reversible rollback v3 -> v2 blocks on active draft, then succeeds cleanly
        ctl.login(self.p, "boss", new_pw)
        d_id = vouchers.save_draft(
            self.p, entry("Journal", "D-BLK", "Rent", "Bank", "10"), status="Draft"
        )
        with self.assertRaisesRegex(ValueError, "draft"):
            migrations.rollback(self.p, 2, "Test rollback")
        vouchers.cancel_draft(self.p, d_id)
        migrations.rollback(self.p, 2, "Clean rollback")
        with closing(sqlite3.connect(self.p)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)

        # Disk-full simulation leaves no corrupt file behind
        target = self.dir / "full.lsbak"
        real_open = Path.open

        def full_open(self_path, *args, **kwargs):
            if self_path == target and args and "wb" in args[0]:
                raise OSError(28, "No space left on device")
            return real_open(self_path, *args, **kwargs)

        with patch.object(Path, "open", full_open), self.assertRaises(OSError):
            ctl.write_new(target, b"data", lambda _: None)
        self.assertFalse(target.exists())

    def test_a8_unified_accounting_bridge(self):
        """A8: Shared preview & source IDs across Local Books and Tally with zero fallback."""
        # 1. Bank statement rows -> identical signed movements in Local Books and Tally preview
        parsed = statement.parse(
            b"Date,Narration,Debit,Credit,Reference\n01/04/2025,Rent payment,3000,,UTR-1\n02/04/2025,Client fee,,8000,UTR-2\n"
        )
        j = e.Journal(self.dir / "bridge.sqlite")
        ledgers = {"Bank": "Bank Accounts", "Rent": "Indirect Expenses", "Sales": "Sales Accounts"}
        reviewed, _ = e.review(
            parsed, "Acme Services", "Bank", ledgers, [], j, [], {0: "Rent", 1: "Sales"}
        )
        bank_plans = bridge.normalize_bank_rows(reviewed, "Acme Services", "Bank")
        local_dest = bridge.Destination.local(self.p, "Acme Services", "Bank")
        tally_dest = bridge.Destination.tally("Acme Services", 9000, "Bank")

        lp = bridge.preview(bank_plans, local_dest)
        tp = bridge.preview(bank_plans, tally_dest)
        self.assertIn("LOCAL BOOKS · Acme Services", lp)
        self.assertIn("TALLYPRIME · Acme Services", tp)
        self.assertEqual(bank_plans[0]["source_id"], "BB-" + reviewed[0]["id"][:12])
        self.assertEqual(bank_plans[0]["signed_paise"], {"Bank": -300000, "Rent": 300000})

        res = bridge.post(bank_plans, local_dest)
        self.assertEqual(res["posted"], 2)
        self.assertEqual(b.report(self.p, END)["income"], "8000.00")
        self.assertEqual(b.report(self.p, END)["expenses"], "3000.00")

        # 2. Register plans -> identical signed movements & LS- source IDs
        reg_row = reg.parse_row(
            dict(
                Date="03/04/2025",
                Invoice="INV-U1",
                Party="Receivables",
                Ledger="Sales",
                Taxable="1000",
                CGST="0",
                SGST="0",
                IGST="0",
                Cess="0",
                Total="1000",
            ),
            None,
            "Sales",
            False,
        )
        reg_plans = reg.invoices("Acme Services", [reg_row], {t: t for t in reg.TAX})
        norm_reg = bridge.normalize_register_plans(reg_plans)
        self.assertEqual(norm_reg[0]["source_id"], "LS-" + reg_plans[0]["id"])
        self.assertEqual(norm_reg[0]["signed_paise"], {"Receivables": 100000, "Sales": -100000})
        bridge.post(norm_reg, local_dest)
        self.assertEqual(b.report(self.p, END)["income"], "9000.00")

        # 3. Failed write to Tally NEVER falls through to Local Books (and wrong company blocked)
        with patch("registers.post", side_effect=ValueError("Tally unreachable")):
            with self.assertRaisesRegex(ValueError, "Tally unreachable"):
                bridge.post(norm_reg, tally_dest, journal=j)
        with self.assertRaisesRegex(ValueError, "does not match"):
            bridge.Destination.local(self.p, "Wrong Company")


if __name__ == "__main__":
    unittest.main()
