"""Phase 5 tests: CA Workspace (G1), Multi-user Server (G2), Branch Sync (G3), and Schema v7 rollback."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

import books as b
import branch_sync as bs
import ca_workspace as ca
import controls as ctl
import local_books as lb
import migrations
import multiuser_server as mus
import operations as op

OWNER_PW = "OwnerStrong#1234"
BOOK_PW = "Bookkeeper#1234"
VIEW_PW = "ViewerOnly#1234"


class Phase5Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _make_company(self, name, title):
        p = self.dir / name
        lb.setup(p, title, "2025-04-01")
        return p

    def test_g1_ca_workspace_isolation_checklists_approvals_and_boundary(self):
        """G1: Reviewer sees only assigned clients; batch cannot cross client boundary; delegated approvals."""
        c1 = self._make_company("alpha.lakeside", "Alpha Co")
        c2 = self._make_company("beta.lakeside", "Beta Co")
        ws = self.dir / "ca_ws.sqlite"
        ca.init_workspace(ws)
        ca.add_client(ws, "alpha", "Alpha Co", c1)
        ca.add_client(ws, "beta", "Beta Co", c2)
        ca.add_reviewer(ws, "partner1", "Senior Partner", role="Partner")
        ca.add_reviewer(ws, "rev1", "Junior Reviewer", role="Reviewer")
        ca.assign_reviewer(ws, "rev1", "alpha", can_approve=True)

        # Reviewer sees ONLY alpha; Partner sees both.
        self.assertEqual([c["client_id"] for c in ca.list_clients(ws, reviewer_id="rev1")], ["alpha"])
        self.assertEqual([c["client_id"] for c in ca.list_clients(ws, reviewer_id="partner1")], ["alpha", "beta"])

        # Deadlines strictly isolated.
        ca.add_deadline(ws, "alpha", "GSTR-3B", "GST", "2025-05-20")
        ca.add_deadline(ws, "beta", "GSTR-3B", "GST", "2025-05-20")
        self.assertEqual(len(ca.list_deadlines(ws, reviewer_id="rev1")), 1)
        with self.assertRaises(PermissionError):
            ca.list_deadlines(ws, reviewer_id="rev1", client_id="beta")

        # Closing checklist & review notes.
        items = ca.init_closing_checklist(ws, "rev1", "alpha", "2025-04")
        self.assertGreaterEqual(len(items), 6)
        ca.update_checklist_item(ws, "rev1", "alpha", "2025-04", "bank_recon", "Completed", note="Matched")
        note = ca.add_review_note(ws, "rev1", "alpha", "2025-04", "Verify rent invoice", target_ref="P-001")
        ca.resolve_review_note(ws, "partner1", "alpha", note["id"])
        with self.assertRaises(PermissionError):
            ca.list_checklist(ws, "rev1", "beta", "2025-04")

        # Delegated approval: maker cannot self-approve; assigned reviewer with can_approve can.
        ap_self = ca.queue_delegated_approval(ws, "alpha", "REQ-1", "Post voucher", "V-1", maker="rev1")
        with self.assertRaises(PermissionError):
            ca.decide_delegated_approval(ws, "rev1", ap_self["id"], "Approved")
        ap_ok = ca.queue_delegated_approval(ws, "alpha", "REQ-2", "Post voucher", "V-2", maker="clerk1")
        res = ca.decide_delegated_approval(ws, "rev1", ap_ok["id"], "Approved", "Verified")
        self.assertEqual(res["status"], "Approved")

        # Batch cannot cross client boundary.
        with self.assertRaisesRegex(ValueError, "boundary"):
            ca.run_client_batch(
                ws, "partner1", "alpha", ["trial_balance"],
                period_start="2025-04-01", period_end="2025-04-30",
                target_client_ids=["alpha", "beta"],
            )
        batch_ok = ca.run_client_batch(
            ws, "rev1", "alpha", ["trial_balance", "audit_chain"],
            period_start="2025-04-01", period_end="2025-04-30",
        )
        self.assertTrue(batch_ok["results"]["audit_chain"]["valid"])

    def test_g2_multiuser_server_concurrency_idempotency_and_recovery(self):
        """G2: Concurrent posts cannot double-post; optimistic conflict 409; session revoke; backup & restore."""
        p = self._make_company("shared.lakeside", "Shared Co")
        ctl.user(p, "alice", "Owner", OWNER_PW)
        ctl.user(p, "bob", "Bookkeeper", BOOK_PW)
        ctl.user(p, "carol", "Viewer", VIEW_PW)
        ctl.logout(p)

        srv = mus.MultiUserServer(self.dir)

        c, alice_login = srv.dispatch("POST", "/api/login", body={"company": "shared.lakeside", "username": "alice", "password": OWNER_PW})
        self.assertEqual(c, 200)
        c, bob_login = srv.dispatch("POST", "/api/login", body={"company": "shared.lakeside", "username": "bob", "password": BOOK_PW})
        self.assertEqual(c, 200)
        c, carol_login = srv.dispatch("POST", "/api/login", body={"company": "shared.lakeside", "username": "carol", "password": VIEW_PW})
        self.assertEqual(c, 200)

        h_alice = {"Authorization": f"Bearer {alice_login['token']}"}
        h_bob = {"Authorization": f"Bearer {bob_login['token']}"}
        h_carol = {"Authorization": f"Bearer {carol_login['token']}"}

        # Viewer cannot post vouchers.
        code, _ = srv.dispatch("POST", "/api/vouchers", headers=h_carol, body={
            "company": "shared.lakeside", "ref": "V-NOPE", "day": "2025-04-01",
            "vtype": "Payment", "memo": "Blocked", "lines": [["rent", 10000], ["bank", -10000]],
        })
        self.assertEqual(code, 403)

        # Concurrent duplicate writes with SAME Idempotency-Key create exactly ONE voucher.
        def post_same(_):
            return srv.dispatch(
                "POST", "/api/vouchers",
                headers={**h_bob, "Idempotency-Key": "IDEM-RENT-1"},
                body={
                    "company": "shared.lakeside", "ref": "RENT-1", "day": "2025-04-05",
                    "vtype": "Payment", "memo": "Office rent", "lines": [["rent", 300000], ["bank", -300000]],
                },
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(post_same, range(4)))
        self.assertTrue(all(code == 201 for code, _ in results))
        seqs = {resp["seq"] for _, resp in results}
        self.assertEqual(len(seqs), 1)
        self.assertEqual(sum(1 for _, resp in results if not resp["replayed"]), 1)

        # Stale expected_seq returns 409 conflict.
        code, _ = srv.dispatch("POST", "/api/vouchers", headers=h_alice, body={
            "company": "shared.lakeside", "ref": "CONFLICT-1", "day": "2025-04-06",
            "vtype": "Payment", "memo": "Stale", "lines": [["rent", 10000], ["bank", -10000]],
            "expected_seq": 0,
        })
        self.assertEqual(code, 409)

        # Backup via Owner API -> restore to second file & compare Trial balance!
        code, bres = srv.dispatch("POST", "/api/backup", headers=h_alice, body={
            "company": "shared.lakeside", "backup_password": "BackupPassword#99", "target_name": "srv.lsbak",
        })
        self.assertEqual(code, 200)
        restored = self.dir / "restored.lakeside"
        ctl.restore(bres["backup_path"], restored, "BackupPassword#99")
        _, tb_orig = srv.dispatch("GET", "/api/reports/trial_balance?company=shared.lakeside&start=2025-04-01&end=2025-04-30", headers=h_carol)
        ctl.login(restored, "alice", OWNER_PW)
        _, rows_restored, _ = lb.statement(restored, "2025-04-01", "2025-04-30", "Trial balance")
        self.assertEqual(tb_orig["rows"], rows_restored)
        ctl.logout(restored)

        # Owner revokes Bob's session -> Bob gets 401 immediately.
        code, _ = srv.dispatch("POST", "/api/sessions/revoke", headers=h_alice, body={
            "company": "shared.lakeside", "user_name": "bob",
        })
        self.assertEqual(code, 200)
        code, _ = srv.dispatch("GET", "/api/reports/pnl?company=shared.lakeside&start=2025-04-01&end=2025-04-30", headers=h_bob)
        self.assertEqual(code, 401)

    def test_g3_branch_sync_double_replay_conflict_revocation_and_consolidated(self):
        """G3: Double replay creates zero duplicates; conflicting master enters review; revoked device blocked."""
        hq = self._make_company("hq.lakeside", "HQ Corp")
        br = self._make_company("br1.lakeside", "Branch 1")

        dev = bs.register_device(hq, "DEV-MUM-1", "MUM", "Mumbai Branch")
        secret = dev["secret"]

        # Branch posts 2 offline vouchers + 1 conflicting master ('rent' as asset instead of expense).
        e1 = bs.queue_voucher_event(
            br, "MUM", "DEV-MUM-1", ref="S-001", day="2025-04-10",
            vtype="Sales", memo="Counter sale", lines=[("cash", 500000), ("sales", -500000)],
        )
        bs.queue_voucher_event(
            br, "MUM", "DEV-MUM-1", ref="P-001", day="2025-04-11",
            vtype="Payment", memo="Branch rent", lines=[("rent", 100000), ("cash", -100000)],
        )
        bs.queue_master_event(
            br, "MUM", "DEV-MUM-1", code="rent", name="Rent Conflict",
            group_name="Other assets", category="asset",
        )

        pkg = bs.export_sync_package(br, "DEV-MUM-1", secret)
        # First apply: 2 vouchers applied, 1 conflicting master queued.
        r1 = bs.apply_sync_package(hq, pkg, secret)
        self.assertEqual(r1["applied"], 2)
        self.assertEqual(r1["skipped_duplicates"], 0)
        self.assertEqual(r1["conflicts"], 1)

        # Replay SAME package a second time: all 3 events skipped, zero duplicates added!
        r2 = bs.apply_sync_package(hq, pkg, secret)
        self.assertEqual(r2["applied"], 0)
        self.assertEqual(r2["skipped_duplicates"], 3)

        with b.transaction(hq) as db:
            # HQ balances match the 2 branch vouchers exactly once; 'rent' remains expense.
            bals = op.balances(db, "2025-04-30")
            self.assertEqual(bals["cash"], 400000)
            self.assertEqual(-bals["sales"], 500000)
            self.assertEqual(bals["rent"], 100000)
            self.assertEqual(db.execute("SELECT category FROM accounts WHERE code='rent'").fetchone()[0], "expense")

        # Resolve conflict cleanly.
        conflicts = bs.list_conflicts(hq)
        self.assertEqual(len(conflicts), 1)
        bs.resolve_conflict(hq, conflicts[0]["id"], "Keep local", reason="HQ chart prevails")
        self.assertEqual(len(bs.list_conflicts(hq)), 0)

        bs.mark_outbox_synced(br, [e1["event_id"]])

        # Consolidated report across HQ + Branch balances cleanly.
        cons = bs.branch_consolidated_report({"HQ": hq, "MUM": br}, "2025-04-01", "2025-04-30")
        self.assertTrue(cons["balanced"])

        # Revoke device -> future sync rejected with PermissionError.
        bs.revoke_device(hq, "DEV-MUM-1", "Lost laptop")
        with self.assertRaises(PermissionError):
            bs.apply_sync_package(hq, pkg, secret)

    def test_schema_v7_upgrade_and_reversible_rollback(self):
        """Schema v7 -> v6 rollback blocks on v7 data and succeeds cleanly when empty."""
        p = self._make_company("v7.lakeside", "V7 Co")
        with b.transaction(p) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)
        bs.register_device(p, "DEV-1", "DEL", "Delhi")
        with self.assertRaises(ValueError):
            migrations.rollback(p, target_version=6, reason="Block test")

        empty = self._make_company("empty7.lakeside", "Empty V7")
        migrations.rollback(empty, target_version=6, reason="Clean rollback")
        with b.transaction(empty) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
        ctl.verify(empty)
        with b.transaction(empty, True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
