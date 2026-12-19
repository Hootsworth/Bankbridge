"""Phase 3 tests: Job work (E6), E5 production extensions, Employees (F1), Payroll (F2), Compliance & Access (F3), Schema v5 rollback."""

from pathlib import Path
import tempfile
import unittest

import books as b
import controls as ctl
import employees as emps
import inventory as inv
import jobwork as jw
import local_books as lb
import migrations
import operations as op
import payroll as pr
import payroll_compliance as pc

OWNER_PW = "OwnerStrong#1234"
BOOK_PW = "Bookkeeper#1234"
VIEW_PW = "ViewerOnly#1234"


class Phase3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "phase3.lakeside"
        lb.setup(self.path, "Lakeside Works Pvt Ltd", "2024-04-01")

    def tearDown(self):
        ctl.logout(self.path)
        self.tmp.cleanup()

    def _add_party(self, name, group):
        with b.transaction(self.path, True) as db:
            lb.insert_account(db, name, group)

    def _seed_stock_item(self, sku, name, unit="kg", method="FIFO"):
        inv.item(
            self.path,
            sku,
            name,
            "Raw",
            "General",
            "",
            "",
            unit,
            "",
            "1",
            method,
            "0",
            "Batch",
        )

    def _check_controls(self):
        with b.transaction(self.path) as db:
            state = inv.Stock(db, "9999-12-31")
            for ledger, expected, actual in inv.controls(db, state, "9999-12-31"):
                self.assertEqual(expected, actual, f"{ledger}: expected {expected} != actual {actual}")

    def test_jobwork_out_and_in_reconciliation_ageing_returns_losses(self):
        """E6: Job Work Out (partial finish + fee + return + loss + ageing) and Job Work In (custody + service fee)."""
        self._add_party("Apex Jobbers", "Suppliers")
        self._add_party("Zenith Textile", "Customers")
        self._seed_stock_item("YARN", "Cotton Yarn", "kg")
        self._seed_stock_item("CLOTH", "Finished Cloth", "m")
        self._seed_stock_item("CUSTMAT", "Customer Fabric", "m")

        # Buy 100 kg yarn for ₹10,000 (₹100/kg).
        inv.move(
            self.path,
            "PUR-YARN-1",
            "2025-01-01",
            "Receive",
            sku="YARN",
            batch="Y1",
            qty="100",
            location=("Main", "A", "Available", ""),
            party="Apex Jobbers",
            value="10000",
        )

        # Job Work Out order: send 80 kg, consume 50 kg into 100 m cloth with ₹2,000 fee,
        # return 20 kg unused, record 10 kg process loss -> held == 0.
        jw.create_order(
            self.path, "JWO-1", "Out", "2025-01-05", "Apex Jobbers", output_sku="CLOTH", planned_qty="100"
        )
        jw.send_material(self.path, "JWO-1", "JWS-1", "2025-01-06", "YARN", "Y1", "80", ("Main", "A", "Available", ""))

        # Cannot close while material is still held.
        with self.assertRaises(ValueError):
            jw.close_order(self.path, "JWO-1", "2025-01-10")

        # Ageing > 365 days check (GST Sec 143 alert) on 2026-02-01.
        recon_open = jw.contractor_reconciliation(self.path, as_of="2026-02-01")
        self.assertEqual(len(recon_open["contractors"]), 1)
        c0 = recon_open["contractors"][0]
        self.assertEqual(c0["held_milli"], 80000)
        self.assertEqual(c0["register_held_milli"], 80000)
        self.assertGreater(c0["max_ageing_days"], 365)
        self.assertIn("365", c0["ageing_alert"])

        # Receive finished cloth: consumes 50 kg (₹5,000) + ₹2,000 fee = ₹7,000 finished stock.
        fin = jw.receive_finished(
            self.path,
            "JWO-1",
            "JWF-1",
            "2025-01-15",
            "CLOTH",
            "C1",
            "100",
            ("Main", "B", "Available", ""),
            [dict(sku="YARN", batch="Y1", qty="50")],
            fee="2000",
        )
        self.assertEqual(fin["finished_value_paise"], 700000)

        # Return 20 kg unused yarn.
        jw.return_unused(self.path, "JWO-1", "JWR-1", "2025-01-16", "YARN", "Y1", "20", ("Main", "A", "Available", ""))

        # Record 10 kg process loss (₹1,000).
        loss = jw.record_loss(self.path, "JWO-1", "JWL-1", "2025-01-17", "YARN", "Y1", "10", loss_type="Shrinkage")
        self.assertEqual(loss["cost_paise"], 100000)

        # Now order reconciles to 0 held and closes cleanly.
        recon_done = jw.contractor_reconciliation(self.path, as_of="2025-01-20")
        o_done = next(o for o in recon_done["orders"] if o["ref"] == "jwo-1")
        self.assertEqual(o_done["held_milli"], 0)
        self.assertEqual(o_done["register_held_milli"], 0)
        self.assertEqual(o_done["consumed_milli"], 50000)
        self.assertEqual(o_done["returned_milli"], 20000)
        self.assertEqual(o_done["loss_milli"], 10000)
        jw.close_order(self.path, "JWO-1", "2025-01-20")

        # Remaining Stock control = 20+20=40 kg yarn (₹4,000) + 100 m cloth (₹7,000) = ₹11,000.
        with b.transaction(self.path) as db:
            st = inv.Stock(db, "9999-12-31")
            self.assertEqual(st.value("yarn"), 400000)
            self.assertEqual(st.value("cloth"), 700000)

        # Job Work In: customer-owned fabric (off balance sheet) + ₹1,500 service fee income.
        jw.create_order(self.path, "JWI-1", "In", "2025-02-01", "Zenith Textile")
        jw.receive_customer_material(self.path, "JWI-1", "JWIR-1", "2025-02-02", "CUSTMAT", "CM1", "50")
        jw.dispatch_customer_material(
            self.path, "JWI-1", "JWID-1", "2025-02-05", "CUSTMAT", "CM1", "50", fee="1500"
        )
        jw.close_order(self.path, "JWI-1", "2025-02-06")

        # Control accounts match to the exact paisa.
        self._check_controls()

    def test_production_partial_finish_writeoff_cancel_and_mrp(self):
        """E5: Partial finish, WIP write-off, production cancellation, and multi-level MRP."""
        self._add_party("Metal Co", "Suppliers")
        self._seed_stock_item("STEEL", "Steel Sheet", "kg")
        self._seed_stock_item("BOLT", "Steel Bolt", "nos")
        self._seed_stock_item("FRAME", "Steel Frame", "nos")
        self._seed_stock_item("CHAIR", "Office Chair", "nos")

        inv.move(
            self.path, "R-STEEL", "2025-04-01", "Receive",
            sku="STEEL", batch="S1", qty="100", location=("Main", "A", "Available", ""), party="Metal Co", value="10000",
        )
        inv.move(
            self.path, "R-BOLT", "2025-04-01", "Receive",
            sku="BOLT", batch="B1", qty="10", location=("Main", "A", "Available", ""), party="Metal Co", value="1000",
        )
        # Multi-level recipes: FRAME needs 2 STEEL; CHAIR needs 1 FRAME + 4 BOLT.
        inv.recipe(self.path, "BOM-FRAME", "FRAME", "1", "STEEL=2")
        inv.recipe(self.path, "BOM-CHAIR", "CHAIR", "1", "FRAME=1,BOLT=4")

        # MRP for 5 chairs: needs 5 FRAME (Make, short 5), 20 BOLT (Buy, avail 10, short 10), 10 STEEL (Buy, avail 100, short 0).
        plan = inv.mrp_plan(self.path, "BOM-CHAIR", "5", as_of="2025-04-02")
        by_sku = {r["sku"]: r for r in plan}
        self.assertEqual(by_sku["frame"]["level"], 1)
        self.assertEqual(by_sku["frame"]["make_or_buy"], "Make")
        self.assertEqual(by_sku["frame"]["shortfall_milli"], 5000)
        self.assertEqual(by_sku["bolt"]["shortfall_milli"], 10000)
        self.assertEqual(by_sku["steel"]["level"], 2)
        self.assertEqual(by_sku["steel"]["gross_milli"], 10000)
        self.assertEqual(by_sku["steel"]["shortfall_milli"], 0)

        # Start order for 5 frames, consume 10 kg steel (₹1,000), add ₹500 overhead -> WIP ₹1,500.
        inv.order(self.path, "PO-1", "2025-04-03", "BOM-FRAME", "5")
        inv.move(
            self.path, "CON-1", "2025-04-04", "Consume",
            sku="STEEL", batch="S1", qty="10", location=("Main", "A", "Available", ""), link="PO-1",
        )
        inv.move(
            self.path, "OH-1", "2025-04-04", "Overhead",
            location=("Main", "A", "Available", ""), value="500", link="PO-1",
        )
        # Partial finish 2 of 5 frames -> transfers 2/5 of ₹1,500 = ₹600 to Stock control, leaves ₹900 WIP.
        inv.partial_finish(self.path, "PF-1", "2025-04-05", "PO-1", "FRAME", "F1", "2", ("Main", "B", "Available", ""))
        # Write off ₹300 spoiled WIP -> leaves ₹600 WIP.
        inv.write_off_wip(self.path, "WO-1", "2025-04-06", "PO-1", "300", reason="Warped frames")
        # Cancel order -> writes off remaining ₹600 WIP, closes order.
        inv.cancel_order(self.path, "CAN-1", "2025-04-07", "PO-1", reason="Order halted")

        with b.transaction(self.path) as db:
            st = inv.Stock(db, "9999-12-31")
            job = st.jobs["po-1"]
            self.assertTrue(job["closed"])
            self.assertTrue(job["cancelled"])
            self.assertEqual(job["cost"], 0)
            self.assertEqual(st.value("frame"), 60000)

        self._check_controls()

    def test_employee_mid_month_joiner_revision_unpaid_absence_overtime_production(self):
        """F1: Mid-month joiner across a salary revision, unpaid absence, overtime and piece-rate pay."""
        emps.add_group(self.path, "Shop Floor", department="Manufacturing", cost_centre="CC-1")
        emps.add_shift(self.path, "Day", "09:00", "17:00", work_hours="8", overtime_mult="1.5")
        emps.add_employee(
            self.path, "E001", "Asha Verma", "2025-04-11",
            group_name="Shop Floor", designation="Technician", state_code="27",
        )
        # Apr 11..20 (10 days) at ₹30,000 basic / ₹6,000 HRA; Apr 21..30 (10 days) revised to ₹45,000 basic / ₹9,000 HRA.
        # On Apr 25: 1 Unpaid leave -> Apr 21..30 has 9 paid days!
        emps.add_salary_revision(
            self.path, "E001", "2025-04-01", "30000", hra="6000",
            allowances={"Conveyance": "3000"}, piece_rate="50", overtime_hourly="200", reason="Joining",
        )
        emps.add_salary_revision(
            self.path, "E001", "2025-04-21", "45000", hra="9000",
            allowances={"Conveyance": "3000"}, piece_rate="60", overtime_hourly="250", reason="Revision",
        )
        emps.set_leave_balance(self.path, "E001", "EL", "2025-26", "5")
        emps.record_attendance(self.path, "E001", "2025-04-15", "Paid leave", leave_type="EL")
        emps.record_attendance(self.path, "E001", "2025-04-25", "Unpaid leave")
        emps.record_attendance(self.path, "E001", "2025-04-18", "Production", overtime_hours="2", units_produced="10")
        emps.record_attendance(self.path, "E001", "2025-04-26", "Production", overtime_hours="4", units_produced="20")

        # Verify EL balance decremented from 5 to 4 days.
        lbs = emps.get_leave_balances(self.path, "E001", "2025-26")
        self.assertEqual(lbs[0]["balance_milli"], 4000)

        with b.transaction(self.path) as db:
            emp = emps._emp_row(db, "E001")
            earn = emps.calculate_period_earnings(db, emp, "2025-04-01", "2025-04-30")

        # Total days in April = 30.
        # Seg 1 (Apr 11..20): 10 paid days -> basic = 30000*10/30 = 10000, hra = 2000, conv = 1000, OT = 2*200 = 400, prod = 10*50 = 500
        # Seg 2 (Apr 21..30): 9 paid days, 1 LOP -> basic = 45000*9/30 = 13500, hra = 2700, conv = 900, OT = 4*250 = 1000, prod = 20*60 = 1200
        self.assertEqual(earn["paid_days_milli"], 19000)
        self.assertEqual(earn["lop_days_milli"], 1000)
        self.assertEqual(earn["basic_paise"], 2350000)
        self.assertEqual(earn["hra_paise"], 470000)
        self.assertEqual(earn["other_earnings_paise"], 190000)
        self.assertEqual(earn["overtime_paise"], 140000)
        self.assertEqual(earn["production_paise"], 170000)

    def test_payroll_run_idempotency_advances_payslip_bank_advice_settlement(self):
        """F2: Payroll run, duplicate prevention, advance recovery, payslip PDF, bank advice & F&F settlement."""
        emps.add_employee(
            self.path, "E101", "Rohan Mehta", "2025-04-01",
            designation="Engineer", state_code="27", bank_account="1234567890", ifsc="HDFC0001234",
            pan="ABCDE1234F", uan="100200300400",
        )
        emps.add_salary_revision(self.path, "E101", "2025-04-01", "40000", hra="10000")

        # Give employee ₹10,000 advance with ₹4,000 monthly deduction.
        pr.issue_advance(self.path, "E101", "ADV-1", "2025-04-05", "10000", "4000", "Bank")

        # Run April 2025 payroll with bonus/reimbursement.
        run1 = pr.process_payroll(
            self.path, "PAY-2025-04", "2025-04-01", "2025-04-30", "2025-04-30",
            adjustments={"E101": {"bonus": "5000", "reimbursement": "2000"}},
        )
        self.assertFalse(run1["duplicate"])

        # Re-running with same ref returns duplicate=True and creates NO second journal.
        run_dup = pr.process_payroll(self.path, "PAY-2025-04", "2025-04-01", "2025-04-30", "2025-04-30")
        self.assertTrue(run_dup["duplicate"])
        self.assertEqual(run_dup["seq"], run1["seq"])

        # Re-running same period with different ref is blocked.
        with self.assertRaises(ValueError):
            pr.process_payroll(self.path, "PAY-2025-04-DUP", "2025-04-01", "2025-04-30", "2025-04-30")

        # Payslip PDF generated cleanly.
        pdf = pr.get_payslip_pdf(self.path, "PAY-2025-04", "E101")
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 500)

        # Bank advice total equals net payable and Salary payable ledger balance.
        advice = pr.bank_advice_csv(self.path, "PAY-2025-04")
        self.assertEqual(advice["total_net_paise"], run1["net_paise"])
        self.assertIn("HDFC0001234", advice["csv_text"])

        with b.transaction(self.path) as db:
            bals = op.balances(db, "2025-04-30")
            self.assertEqual(-bals["salary payable"], run1["net_paise"])
            self.assertEqual(bals["employee advances"], 600000)  # ₹10,000 - ₹4,000

        # Pay payroll run -> Salary payable clears to 0.
        pr.pay_payroll(self.path, "PAY-2025-04", "SALPAY-2025-04", "2025-05-01", "Bank")
        with b.transaction(self.path) as db:
            self.assertEqual(op.balances(db, "2025-05-01")["salary payable"], 0)

        # Final settlement on 2025-05-15 recovers remaining ₹6,000 advance.
        fnf = pr.final_settlement(
            self.path, "E101", "FNF-E101", "2025-05-15", "2025-05-16",
            leave_encash_days="6", gratuity="5000", bonus="1000", bank_ledger="Bank",
        )
        self.assertEqual(fnf["advance_recovery_paise"], 600000)
        self.assertEqual(fnf["leave_encashment_paise"], 800000)  # 40000 * 6 / 30
        self.assertEqual(emps.get_employee(self.path, "E101")["status"], "Exited")
        self.assertEqual(pr.list_advances(self.path, "E101")[0]["status"], "Closed")
        with b.transaction(self.path) as db:
            bals = op.balances(db, "2025-05-31")
            self.assertEqual(bals["employee advances"], 0)
            self.assertEqual(bals["salary payable"], 0)

    def test_payroll_compliance_pf_esi_pt_tds_and_independent_access(self):
        """F3: Period/state-specific PF, ESI, PT, TDS rules, statutory reports, and independent payroll access."""
        with b.transaction(self.path) as db:
            # PF capped at ₹15,000 wage.
            pf = pc.calc_pf(db, 2500000, "2025-04-30")
            self.assertEqual(pf["emp_pf"], 180000)
            self.assertEqual(pf["er_eps"], 125000)
            self.assertEqual(pf["er_epf"], 55000)

            # ESI applies <= ₹21,000 and is 0 above ₹21,000.
            esi_in = pc.calc_esi(db, 2000000, "2025-04-30")
            self.assertTrue(esi_in["applicable"])
            self.assertEqual(esi_in["emp_esi"], 15000)  # 0.75% of 20000
            self.assertEqual(esi_in["er_esi"], 65000)   # 3.25% of 20000
            esi_out = pc.calc_esi(db, 2200000, "2025-04-30")
            self.assertFalse(esi_out["applicable"])
            self.assertEqual(esi_out["emp_esi"], 0)

            # State PT: MH normal ₹200 vs Feb ₹300; KA ₹200 at >= ₹25k; DL ₹0.
            self.assertEqual(pc.calc_pt(db, 2000000, "27", "2025-04-30"), 20000)
            self.assertEqual(pc.calc_pt(db, 2000000, "27", "2025-02-28"), 30000)
            self.assertEqual(pc.calc_pt(db, 2000000, "29", "2025-04-30"), 0)
            self.assertEqual(pc.calc_pt(db, 2500000, "29", "2025-04-30"), 20000)
            self.assertEqual(pc.calc_pt(db, 5000000, "07", "2025-04-30"), 0)

            # Period-specific TDS: ₹12,00,000 annual gross under New Regime:
            # FY 24-25 -> taxable 11.25L -> positive tax; FY 25-26 -> taxable 11.25L <= 12L rebate -> 0 tax!
            tds_2425 = pc.calc_annual_tds(db, 120000000, "New", "2025-03-31")
            tds_2526 = pc.calc_annual_tds(db, 120000000, "New", "2025-04-30")
            self.assertGreater(tds_2425["annual_tds_paise"], 0)
            self.assertEqual(tds_2526["annual_tds_paise"], 0)

        # Create employees & run payroll to test statutory exports.
        emps.add_employee(
            self.path, "E201", "Meera Nair", "2025-04-01",
            state_code="27", uan="101010101010", esic_no="3100000001", pan="BBBBB1234B",
        )
        emps.add_salary_revision(self.path, "E201", "2025-04-01", "18000")
        pr.process_payroll(self.path, "PAY-COMP-1", "2025-04-01", "2025-04-30", "2025-04-30")

        ecr = pc.pf_ecr_report(self.path, "PAY-COMP-1")
        self.assertIn("#~#", ecr["ecr_text"])
        self.assertIn("101010101010", ecr["ecr_text"])
        esi_rep = pc.esi_return_report(self.path, "PAY-COMP-1")
        self.assertEqual(len(esi_rep["rows"]), 1)
        pt_rep = pc.pt_return_report(self.path, "PAY-COMP-1")
        self.assertIn("27", pt_rep["by_state"])
        tds_rep = pc.tds_salary_report(self.path, 2025)
        self.assertEqual(tds_rep["fy"], "2025-26")
        self.assertEqual(len(tds_rep["rows"]), 1)

        # Independent payroll access control.
        ctl.user(self.path, "alice", "Owner", OWNER_PW)
        ctl.user(self.path, "bob", "Bookkeeper", BOOK_PW)
        ctl.user(self.path, "carol", "Viewer", VIEW_PW)

        # Bookkeeper can read ledger balances but CANNOT view payroll by default.
        ctl.login(self.path, "bob", BOOK_PW)
        with b.transaction(self.path) as db:
            self.assertIsInstance(op.balances(db, "2025-04-30"), dict)
        with self.assertRaises(PermissionError):
            emps.list_employees(self.path)
        with self.assertRaises(PermissionError):
            pr.list_runs(self.path)

        # Owner grants Viewer payroll access to Carol; Carol can view but cannot process.
        ctl.login(self.path, "alice", OWNER_PW)
        pc.set_payroll_access(self.path, "carol", "Viewer")
        ctl.login(self.path, "carol", VIEW_PW)
        self.assertEqual(len(emps.list_employees(self.path)), 1)
        with self.assertRaises(PermissionError):
            emps.add_employee(self.path, "E999", "Blocked", "2025-04-01")

        # Cannot remove Admin from the last remaining Admin.
        ctl.login(self.path, "alice", OWNER_PW)
        with self.assertRaises(ValueError):
            pc.set_payroll_access(self.path, "alice", "None")

    def test_schema_v5_upgrade_and_reversible_rollback(self):
        """Schema v5 -> v4 rollback blocks on v5 data and succeeds cleanly when empty."""
        with b.transaction(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)

        # Add an employee -> rollback to v4 must block.
        emps.add_employee(self.path, "E001", "Test Emp", "2025-04-01")
        with self.assertRaises(ValueError):
            migrations.rollback(self.path, target_version=4, reason="Test block")

        # Fresh empty company rolls back v6 -> v5 -> v4 cleanly, verifies, and re-upgrades.
        empty = Path(self.tmp.name) / "empty.lakeside"
        lb.setup(empty, "Empty Co", "2025-04-01")
        migrations.rollback(empty, target_version=4, reason="Reversible test")
        with b.transaction(empty) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
        ctl.verify(empty)
        with b.transaction(empty, True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
