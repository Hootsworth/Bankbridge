"""Comprehensive Phase 2 tests: unified inventory, multi-item invoicing/orders, POS, GST, returns & addresses."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

import books as b
import commerce as co
import controls as ctl
import inventory as inv
import local_books as lb
import migrations
import operations as op
import supply
import tax_returns as tr
import unified_commerce as uc

D = "2026-04-01"
D2 = "2026-04-02"
D3 = "2026-04-03"
END = "2027-03-31"
GSTIN = "27AAPFU0939F1ZV"
LOC = ("Main", "A", "Available")


class Phase2Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.p = self.dir / "phase2.lakeside"
        self.addCleanup(ctl.logout, self.p)
        lb.setup(self.p, "Lakeside Trading", D)
        lb.add(self.p, "Acme Customer", "Customers")
        lb.add(self.p, "Metro Supplier", "Suppliers")
        supply.registration(self.p, GSTIN, D, "Regular")
        supply.rate(self.p, "4820", D, "18", "0", "Notebook rate")
        supply.rate(self.p, "9983", D, "18", "0", "Service rate")
        inv.item(
            self.p, "NB", "Notebook", "Stationery", "Books", "", "", "pcs", "box", "10", "FIFO", "2", "Batch"
        )
        inv.item(
            self.p, "SUGAR", "Sugar", "Grocery", "Bulk", "", "", "kg", "bag", "10", "Moving average", "1", "Batch"
        )
        inv.item(
            self.p, "LAP", "Laptop", "Electronics", "IT", "", "", "unit", "", "1", "FIFO", "1", "Serial"
        )

    def _assert_controls_reconciled(self):
        with b.transaction(self.p) as db:
            state = inv.Stock(db, "9999-12-31")
            for ledger, expected, actual in inv.controls(db, state, "9999-12-31"):
                self.assertEqual(
                    expected,
                    actual,
                    f"{ledger} mismatch: register={expected}, gl={actual}",
                )

    def test_single_transaction_purchase_and_sale_with_gst_and_gstr1(self):
        """Multi-item purchase (with freight & input GST) + sales invoice (stock + COGS + output GST + GSTR-1 + PDF)."""
        # Purchase 1 box (10 pcs) notebooks @ ₹100 + ₹10 freight, plus 1 service line @ ₹50, 18% intra-state GST
        p_res = uc.create_purchase_invoice(
            self.p,
            "PUR-1",
            D,
            "Metro Supplier",
            [
                dict(sku="NB", qty="1", unit="box", rate="100", hsn="4820", batch="b1", location=LOC),
                dict(description="Inspection fee", ledger="Purchases", qty="1", rate="50", hsn="9983"),
            ],
            company_gstin=GSTIN,
            supplier_gstin=GSTIN,
            place="27",
            supply_type="Taxable",
            freight="10",
        )
        # Supplier total = (100+50) + 18% tax (27) + freight (10) = 187.00
        self.assertEqual(p_res["total_paise"], 18700)
        self._assert_controls_reconciled()
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).value("nb"), 11000)  # 100 + 10 freight = ₹11/pc

        # Add multiple party addresses
        uc.add_address(
            self.p, "Acme Customer", "HQ", "Billing", "10 MG Road, Mumbai", state_code="27", gstin=GSTIN, is_default=True
        )
        uc.add_address(
            self.p, "Acme Customer", "Depot", "Shipping", "42 MIDC Pune", state_code="27", is_default=True
        )
        self.assertEqual(len(uc.list_addresses(self.p, "Acme Customer")), 2)

        # Single atomic multi-item Sales invoice: 3 notebooks @ ₹30 + 1 setup service @ ₹100 (18% GST)
        s_res = uc.create_sales_invoice(
            self.p,
            "INV-1",
            D2,
            "Acme Customer",
            [
                dict(sku="NB", qty="3", unit="Base", rate="30", hsn="4820", batch="b1", location=LOC),
                dict(description="Setup service", ledger="Sales", qty="1", rate="100", hsn="9983"),
            ],
            gstin=GSTIN,
            recipient_gstin=GSTIN,
            place="27",
            supply_type="Taxable",
        )
        # Taxable = 90 + 100 = 190, Tax = 34.20 (17.10 CGST + 17.10 SGST), Total = 224.20
        # COGS = 3 * ₹11 = ₹33.00
        self.assertEqual(s_res["subtotal_paise"], 19000)
        self.assertEqual(s_res["tax_paise"], 3420)
        self.assertEqual(s_res["total_paise"], 22420)
        self.assertEqual(s_res["cogs_paise"], 3300)
        self.assertEqual(s_res["gross_profit_paise"], 15700)
        self._assert_controls_reconciled()

        # Verify inventory remaining = 7 pcs worth ₹77.00
        with b.transaction(self.p) as db:
            st = inv.Stock(db)
            self.assertEqual(st.value("nb"), 7700)
            self.assertEqual(st.on_hand_milli(("nb", "b1", *inv.loc(*LOC))), 7000)
            # Verify Tax Centre automatically sees this invoice in source_books!
            gstr_books = tr.source_books(db, GSTIN)["2026-04"]
            self.assertTrue(any(r["ref"] == "inv-1" for r in gstr_books.values()))

        # Verify customer outstanding equals grand total
        age = co.ageing(self.p, D2, party="Acme Customer")
        self.assertEqual(age[0][-2], "224.20")

        # Verify PDF snapshot stored with both addresses
        doc = uc.get_doc(self.p, "INV-1")
        self.assertTrue(doc["pdf"].startswith(b"%PDF"))
        self.assertEqual(doc["billing_address"], "10 MG Road, Mumbai")
        self.assertEqual(doc["shipping_address"], "42 MIDC Pune")

        # Verify atomic rollback on insufficient stock (no partial journal or Supply event)
        before_count = len(b.report(self.p, END)["journal"])
        with self.assertRaisesRegex(ValueError, "free units"):
            uc.create_sales_invoice(
                self.p,
                "INV-FAIL",
                D2,
                "Acme Customer",
                [dict(sku="NB", qty="50", rate="30", hsn="4820", batch="b1", location=LOC)],
                gstin=GSTIN,
                place="27",
                supply_type="Taxable",
            )
        self.assertEqual(len(b.report(self.p, END)["journal"]), before_count)
        self._assert_controls_reconciled()

    def test_order_reserve_partial_fulfil_return_replacement_cancel(self):
        """Multi-item Sales order auto-reserves -> partial invoices -> return (restock + auto-allocate) -> replacement -> cancel."""
        uc.create_purchase_invoice(
            self.p, "PUR-NB", D, "Metro Supplier",
            [dict(sku="NB", qty="10", rate="10", batch="b1", location=LOC)],
        )
        ord_res = uc.create_order(
            self.p, "Sales order", "SO-1", D, "Acme Customer",
            [dict(sku="NB", qty="6", rate="25", hsn="4820", batch="b1", location=LOC)],
            auto_reserve=True,
        )
        self.assertEqual(len(ord_res["reservations"]), 1)
        # Available-to-promise = 10 - 6 = 4
        with b.transaction(self.p) as db:
            st = inv.Stock(db)
            self.assertEqual(st.free_milli(("nb", "b1", *inv.loc(*LOC))), 4000)

        # Fulfil in 2 partial invoices (2 + 4)
        uc.create_sales_invoice(
            self.p, "SI-1", D2, "Acme Customer",
            [dict(sku="NB", qty="2", rate="25", hsn="4820", order_line_no=1)],
            order_ref="SO-1", gstin=GSTIN, place="27", supply_type="Taxable",
        )
        self.assertEqual(uc.get_doc(self.p, "SO-1")["status"], "Partial")
        uc.create_sales_invoice(
            self.p, "SI-2", D2, "Acme Customer",
            [dict(sku="NB", qty="4", rate="25", hsn="4820", order_line_no=1)],
            order_ref="SO-1", gstin=GSTIN, place="27", supply_type="Taxable",
        )
        self.assertEqual(uc.get_doc(self.p, "SO-1")["status"], "Fulfilled")
        self._assert_controls_reconciled()

        # Partial Sales Return of 1 notebook from SI-2 (restocks + auto-allocates credit note)
        ret = uc.create_return(
            self.p, "SI-2", "CN-1", D3,
            [dict(line_no=1, qty="1")],
            "Damaged cover", restock=True, auto_allocate=True,
        )
        self.assertEqual(ret["restocked_cost_paise"], 1000)
        self.assertEqual(ret["total_paise"], 2950)  # 25 + 18% GST = 29.50
        # SI-2 open balance reduced from 118.00 to 88.50 (exact once!)
        age_si2 = [r for r in co.ageing(self.p, D3, party="Acme Customer") if r[1] == "si-2"]
        self.assertEqual(age_si2[0][-2], "88.50")
        self._assert_controls_reconciled()

        # Issue linked replacement invoice for the returned unit
        rep = uc.create_replacement(self.p, "CN-1", "REP-1", D3)
        self.assertEqual(rep["total_paise"], 2950)
        self._assert_controls_reconciled()

        # Separate order cancelled cleanly releases reservation
        uc.create_order(
            self.p, "Sales order", "SO-CAN", D3, "Acme Customer",
            [dict(sku="NB", qty="2", rate="25", batch="b1", location=LOC)],
            auto_reserve=True,
        )
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).free_milli(("nb", "b1", *inv.loc(*LOC))), 2000)
        uc.cancel_order(self.p, "SO-CAN", D3, "Customer cancelled")
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).free_milli(("nb", "b1", *inv.loc(*LOC))), 4000)

    def test_integrated_pos_sale_refund_and_shift_reconciliation(self):
        """POS counter sale & refund update stock, GST, COGS and Cash/Card/UPI shift handover together."""
        uc.create_purchase_invoice(
            self.p, "PUR-POS", D, "Metro Supplier",
            [dict(sku="NB", qty="5", rate="50", batch="b1", location=LOC)],
        )
        op.open_shift(self.p, "SH1", D, "Cash", "Bank", "100")
        # Sell 2 notebooks @ ₹118 inclusive (₹100 base + ₹9 CGST + ₹9 SGST each = ₹236 total)
        pos = uc.pos_sale(
            self.p, "SH1", "POS-1", D,
            [dict(sku="NB", qty="2", rate="118", hsn="4820", batch="b1", location=LOC)],
            cash="100", card="36", upi="100",
            gstin=GSTIN, place="27", pricing="Inclusive",
        )
        self.assertEqual(pos["total_paise"], 23600)
        self.assertEqual(pos["tax_paise"], 3600)
        self.assertEqual(pos["cogs_paise"], 10000)
        self._assert_controls_reconciled()

        # Partial POS refund: 1 notebook (₹50 cash + ₹68 UPI = ₹118)
        ref = uc.pos_refund(
            self.p, "SH1", "POSR-1", D, "POS-1",
            [dict(line_no=1, qty="1")],
            cash="50", card="0", upi="68",
            restock=True, reason="Changed mind",
        )
        self.assertEqual(ref["refunded_paise"], 11800)
        self.assertEqual(ref["restocked_cost_paise"], 5000)
        self._assert_controls_reconciled()

        # Handover: float 100 + cash 50 = 150, card = 36, UPI = 32 -> variance [0, 0, 0]
        diff = op.close_shift(self.p, "SH1", D, "150", "36", "32", "Exact")
        self.assertEqual(diff, [0, 0, 0])
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).value("nb"), 20000)  # 4 pcs left @ ₹50

    def test_fractional_quantities_conversions_bulk_serials_backdate_cogs(self):
        """Fractional kg/g unit conversions, bulk serial receipt, stock return, and backdated COGS replay."""
        inv.add_unit_conversion(self.p, "SUGAR", "g", "0.001")
        loc4 = inv.loc(*LOC)
        # Receive 1.5 bags (15 kg) @ ₹600 (₹40/kg)
        inv.move(
            self.p, "SP1", D2, "Receive", "SUGAR", "lot1", "1.5", loc4, pack="bag", party="Metro Supplier", value="600"
        )
        # Sell 2.250 kg + 750 g (0.750 kg) = 3.000 kg -> 12.000 kg remaining worth ₹480.00
        uc.create_sales_invoice(
            self.p, "SS1", D3, "Acme Customer",
            [
                dict(sku="SUGAR", qty="2.25", unit="kg", rate="60", batch="lot1", location=LOC),
                dict(sku="SUGAR", qty="750", unit="g", rate="0.06", batch="lot1", location=LOC),
            ],
        )
        self._assert_controls_reconciled()
        with b.transaction(self.p) as db:
            st = inv.Stock(db)
            self.assertEqual(st.on_hand_milli(("sugar", "lot1", *loc4)), 12000)
            self.assertEqual(st.value("sugar"), 48000)

        # Backdated cheaper receipt (5 kg @ ₹100 = ₹20/kg) recalculates Moving Avg COGS on unified sale!
        inv.move(
            self.p, "SP-EARLY", D, "Receive", "SUGAR", "lot0", "5", loc4, party="Metro Supplier", value="100"
        )
        # Total pool was 20 kg worth ₹700 (₹35/kg); 3 kg sold -> COGS = ₹105.00; 17 kg left = ₹595.00
        self._assert_controls_reconciled()
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).value("sugar"), 59500)

        # Bulk serial receive (3 laptops for ₹1000 -> 333.33, 333.33, 333.34)
        s_res = inv.receive_serials(
            self.p, "LAP-BUY", D, "LAP", ["SN-001", "SN-002", "SN-003"], LOC, "Metro Supplier", "1000"
        )
        self.assertEqual(s_res["count"], 3)
        self._assert_controls_reconciled()
        with b.transaction(self.p) as db:
            self.assertEqual(inv.Stock(db).value("lap"), 100000)

        # Standalone stock return on sugar early receipt (Return out 1 kg)
        inv.stock_return(self.p, "SR-1", D3, "SP-EARLY", "1", LOC, "Short weight")
        self._assert_controls_reconciled()

    def test_schema_v4_upgrade_and_reversible_rollback(self):
        """Reversible schema v4 -> v3 rollback blocks on v4 data and succeeds cleanly when empty."""
        clean = self.dir / "clean.lakeside"
        lb.setup(clean, "Clean Co", D)
        with closing(sqlite3.connect(clean)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)

        uc.add_address(clean, "Receivables", "Main", "Both", "1 Park Street")
        with self.assertRaisesRegex(ValueError, "address"):
            migrations.rollback(clean, 3, "Blocked test")

        uc.remove_address(clean, "Receivables", "Main")
        migrations.rollback(clean, 3, "Clean rollback")
        with closing(sqlite3.connect(clean)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertIsNone(
                db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='commercial_docs'").fetchone()
            )
        # Re-opening with write automatically upgrades v3 -> latest schema again
        lb.add(clean, "Extra", "Customers")
        with closing(sqlite3.connect(clean)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
