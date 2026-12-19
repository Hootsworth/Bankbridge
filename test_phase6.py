"""Phase 6 tests: Developer API & ReportingDriver (G4), Extensions/Custom Fields/Forms/Reports/TDL (G5),
UX/Search/Sample/Diagnostics/Messaging (G6), and Schema v8 rollback."""

from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

import books as b
import controls as ctl
import developer_api as api
import extensions as ext
import local_books as lb
import migrations
import ux_tools as ux

OWNER_PW = "OwnerStrong#1234"
BOOK_PW = "Bookkeeper#1234"


class Phase6Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "phase6.lakeside"
        lb.setup(self.path, "Lakeside API Corp", "2025-04-01")

    def tearDown(self):
        ctl.logout(self.path)
        self.tmp.cleanup()

    def test_g4_reporting_driver_rebuilds_sample_and_survives_schema_upgrade(self):
        """G4: Read-only ReportingDriver rebuilds sample totals accurately across v2 and v8."""
        sample = self.dir / "sample.lakeside"
        ux.create_sample_company(sample)
        drv = api.ReportingDriver(sample)
        meta = drv.metadata()
        self.assertEqual(meta["api_version"], "1.0")
        self.assertEqual(meta["schema_version"], b.SCHEMA_VERSION)
        tb = drv.trial_balance("2025-04-30")
        self.assertTrue(tb["balanced"])
        pl = drv.profit_and_loss("2025-04-01", "2025-04-30")
        self.assertEqual(pl["net_profit_paise"], 900000)  # ₹12,000 - ₹3,000 = ₹9,000
        bs = drv.balance_sheet("2025-04-30")
        self.assertTrue(bs["balanced"])

        # Compatibility across older schema v2 file (no journal_lines table).
        v2 = self.dir / "legacy_v2.lakeside"
        lb.setup(v2, "Legacy V2", "2025-04-01")
        with b.transaction(v2, True) as db:
            b._record(db, "V2-1", "2025-04-01", "Capital", [("bank", 500000), ("capital", -500000)])
        migrations.rollback(v2, target_version=2, reason="Test v2 driver")
        drv2 = api.ReportingDriver(v2)
        self.assertEqual(drv2.metadata()["schema_version"], 2)
        self.assertTrue(drv2.trial_balance("2025-04-30")["balanced"])

    def test_g4_developer_api_scopes_webhooks_hmac_and_csv_xml_adapters(self):
        """G4: API key scoping, webhook queue + HMAC delivery, CSV and XML interchange."""
        ro_key = api.create_api_key(self.path, "BI Reader", ["read:reports", "read:masters"])
        rw_key = api.create_api_key(self.path, "ERP Writer", ["write:vouchers", "read:journal", "manage:webhooks"])

        srv = api.DeveloperAPI(self.dir)
        # Missing key -> 401
        code, _ = srv.dispatch("GET", f"/api/v1/ledgers?company={self.path.name}")
        self.assertEqual(code, 401)
        # Wrong scope -> 403
        code, _ = srv.dispatch(
            "POST", "/api/v1/vouchers",
            headers={"X-API-Key": ro_key["api_key"]},
            body={"company": self.path.name, "ref": "V1", "day": "2025-04-01", "lines": [["rent", 1000], ["bank", -1000]]},
        )
        self.assertEqual(code, 403)

        # Register webhook (starts disabled) -> enable -> post voucher -> queued -> dispatch!
        sub = api.register_webhook(self.path, "Slack Hook", "https://example.invalid/hook", ["voucher.posted"])
        self.assertFalse(sub["enabled"])
        api.set_webhook_enabled(self.path, sub["id"], True)

        code, res = srv.dispatch(
            "POST", "/api/v1/vouchers",
            headers={"X-API-Key": rw_key["api_key"]},
            body={
                "company": self.path.name, "ref": "API-V1", "day": "2025-04-05",
                "vtype": "Payment", "memo": "API rent", "lines": [["rent", 250000], ["bank", -250000]],
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(res["webhooks_queued"], 1)

        seen_calls = []

        def fake_transport(url, headers, body_bytes):
            seen_calls.append((url, headers, body_bytes))
            return 200, ""

        deliv = api.dispatch_queued_deliveries(self.path, fake_transport)
        self.assertEqual(deliv["delivered"], 1)
        self.assertEqual(len(seen_calls), 1)
        self.assertEqual(seen_calls[0][1]["X-Lakeside-Event"], "voucher.posted")
        self.assertEqual(len(seen_calls[0][1]["X-Lakeside-Signature"]), 64)

        # CSV & XML exports.
        code, csv_res = srv.dispatch(
            "GET", f"/api/v1/export/csv?company={self.path.name}",
            headers={"X-API-Key": rw_key["api_key"]},
        )
        self.assertEqual(code, 200)
        self.assertIn("api-v1", csv_res["content"])
        code, xml_res = srv.dispatch(
            "GET", f"/api/v1/export/xml?company={self.path.name}",
            headers={"X-API-Key": rw_key["api_key"]},
        )
        self.assertEqual(code, 200)
        root = ET.fromstring(xml_res["content"])
        self.assertEqual(root.tag, "LakesideExport")

        # Revoke key -> 401.
        api.revoke_api_key(self.path, ro_key["key_id"])
        code, _ = srv.dispatch(
            "GET", f"/api/v1/ledgers?company={self.path.name}",
            headers={"X-API-Key": ro_key["api_key"]},
        )
        self.assertEqual(code, 401)

    def test_g5_extensions_permissions_custom_fields_voucher_form_report_designer_and_tdl(self):
        """G5: Binary/TDL rejection, typed custom fields, voucher forms, AST-safe report designer & TDL mapper."""
        # Reject raw TDL/TCP binaries.
        with self.assertRaises(ValueError):
            ext.install_extension(self.path, "bad-tdl", "Raw TDL", "1.0", ["read_reports"], {"format": "tdl"})

        ext.install_extension(
            self.path, "ext-crm", "CRM Fields", "1.0", ["write_custom_fields", "register_report"],
            {"format": "declarative", "description": "Adds PO number"},
        )
        with b.transaction(self.path) as db:
            self.assertTrue(ext.require_extension_permission(db, "ext-crm", "write_custom_fields"))
            with self.assertRaises(PermissionError):
                ext.require_extension_permission(db, "ext-crm", "export_data")

        # Typed custom fields & validation.
        ext.define_custom_field(self.path, "voucher", "po_no", "PO Number", "text", required=True)
        ext.define_custom_field(self.path, "voucher", "priority", "Priority", "choice", choices=["Low", "High"])
        with self.assertRaises(ValueError):
            ext.set_custom_field_value(self.path, "voucher", "V-1", "priority", "InvalidChoice")

        # Custom voucher form with max_amount & required custom field.
        ext.define_voucher_form(
            self.path, "petty-cash", "Petty Cash", "Payment",
            layout=[{"field": "po_no"}],
            validation={"require_memo": True, "max_amount_paise": 500000, "required_custom_fields": ["po_no"]},
        )
        with self.assertRaises(ValueError):
            ext.post_custom_voucher_form(
                self.path, "petty-cash", ref="PC-1", day="2025-04-05", memo="Tea",
                lines=[("rent", 100000), ("cash", -100000)], custom_values={},
            )
        ext.post_custom_voucher_form(
            self.path, "petty-cash", ref="PC-1", day="2025-04-05", memo="Stationery",
            lines=[("rent", 100000), ("cash", -100000)], custom_values={"po_no": "PO-99", "priority": "High"},
        )
        self.assertEqual(ext.get_custom_field_values(self.path, "voucher", "PC-1")["po_no"], "PO-99")

        # Report designer with AST-safe formula evaluator (blocks code injection!).
        with self.assertRaises(ValueError):
            ext._safe_eval_formula("__import__('os').system('echo x')", {"amount": 10})
        ext.save_custom_report(
            self.path, "rent-check", "Rent Check", "journal",
            {"filters": {"account": "rent"}, "formulas": {"gst_est": "amount * 0.18"}},
            pinned=True,
        )
        rep = ext.run_custom_report(self.path, "rent-check")
        self.assertEqual(rep["count"], 1)
        self.assertAlmostEqual(rep["rows"][0]["gst_est"], 18000.0)

        # TDL migration analyzer.
        tdl = "[System: UDF]\n  VehicleNo : String : 1001\n[Report: Custom Sales]\n[#Form: Sales Color]"
        parsed = ext.analyze_tdl_snippet(tdl)
        self.assertEqual(parsed["udf_sections"], 1)
        self.assertEqual(len(parsed["udfs"]), 1)
        self.assertIn("Custom Sales", parsed["reports"])
        self.assertIn("Sales Color", parsed["forms"])

    def test_g6_keyboard_command_palette_sample_company_diagnostics_and_recent_companies(self):
        """G6: Global search, recent companies cap, dark mode pref, sample company, dashboard & diagnostics."""
        sample = self.dir / "studio.lakeside"
        ux.create_sample_company(sample)
        ux.set_ui_pref(sample, "theme", "dark")
        self.assertEqual(ux.get_ui_pref(sample, "theme"), "dark")

        hits = ux.global_search(sample, "notebook")
        self.assertTrue(hits)
        cmd_hits = ux.global_search(sample, "payroll")
        self.assertTrue(any(h["kind"] == "Command" for h in cmd_hits))

        m = ux.dashboard_metrics(sample, "2025-04-01", "2025-04-30")
        self.assertTrue(m["audit_chain_valid"])
        self.assertEqual(m["revenue_paise"], 1200000)
        self.assertEqual(m["net_profit_paise"], 900000)

        diag = ux.run_diagnostics(sample)
        self.assertTrue(diag["healthy"], diag["checks"])

        store = self.dir / "recent.json"
        for i in range(12):
            ux.record_recent_company(self.dir / f"co-{i}.lakeside", f"Company {i}", store_path=store)
        recent = ux.list_recent_companies(store_path=store)
        self.assertEqual(len(recent), 10)
        self.assertEqual(recent[0]["name"], "Company 11")

    def test_g6_outbound_messaging_requires_recipient_and_approval(self):
        """G6: Outbound sharing blocked without explicit recipient AND independent approval."""
        ctl.user(self.path, "alice", "Owner", OWNER_PW)
        ctl.user(self.path, "bob", "Bookkeeper", BOOK_PW)

        ctl.login(self.path, "bob", BOOK_PW)
        with self.assertRaises(ValueError):
            ux.prepare_outbound_message(self.path, "Email", "", "Invoice", "Body")
        msg = ux.prepare_outbound_message(self.path, "Email", "client@example.com", "Invoice S-1", "Attached")

        sent = []
        with self.assertRaises(PermissionError):
            ux.send_outbound_message(self.path, msg["id"], lambda m: sent.append(m))

        # Owner approves (distinct from Bookkeeper preparer) -> send succeeds!
        ctl.login(self.path, "alice", OWNER_PW)
        ux.approve_outbound_message(self.path, msg["id"])
        ux.send_outbound_message(self.path, msg["id"], lambda m: sent.append(m))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["recipient"], "client@example.com")

    def test_schema_v8_upgrade_and_reversible_rollback(self):
        """Schema v8 -> v7 rollback blocks on v8 data and succeeds cleanly when empty."""
        with b.transaction(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)
        api.create_api_key(self.path, "Temp Key", ["read:reports"])
        with self.assertRaises(ValueError):
            migrations.rollback(self.path, target_version=7, reason="Block check")

        empty = self.dir / "empty8.lakeside"
        lb.setup(empty, "Empty V8", "2025-04-01")
        migrations.rollback(empty, target_version=7, reason="Clean rollback")
        with b.transaction(empty) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
        ctl.verify(empty)
        with b.transaction(empty, True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
