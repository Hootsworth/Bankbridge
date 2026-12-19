"""Phase 4 tests: Inward GST/RCM/blocked/cess, Export/SEZ WPAY, partial advances, CMP-08,
GSTR-1/1A/3B/2B & JSON, Sec 49/Rule 88A ITC offset, shared TDS challans & FVU,
MSME Sec 15/16/43B(h) & Form-1, Schedule III Division I, Form 3CD/Rule 11(g), and schema v6 rollback."""

from pathlib import Path
import json
import tempfile
import unittest

import books as b
import controls as ctl
import indian_tax as itax
import local_books as lb
import migrations
import operations as op
import statutory_reports as sr
import supply
import tax_returns as tr
import withholding as wh

G = "27AAPFU0939F1ZV"
G_SUP = G
TAN = "ABCD12345E"
PAN1 = "ABCDE1234F"
PAN2 = "FGHIJ5678K"


class Phase4Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "phase4.lakeside"
        lb.setup(self.path, "Lakeside Tax Pvt Ltd", "2025-04-01")
        with b.transaction(self.path, True) as db:
            lb.insert_account(db, "Client Co", "Customers")
            lb.insert_account(db, "Vendor One", "Suppliers")
            lb.insert_account(db, "Vendor Two", "Suppliers")
        supply.registration(self.path, G, "2025-04-01", "Regular")
        supply.rate(self.path, "9983", "2025-04-01", "18", "0", "Notification 11/2017")
        supply.rate(self.path, "8703", "2025-04-01", "28", "15", "Auto Cess")

    def tearDown(self):
        ctl.logout(self.path)
        self.tmp.cleanup()

    def _post_supply(self, ref, dt, kind, amount, *, recipient=G, place="27", hsn="9983", pricing="Exclusive", original="", note=""):
        args = (ref, dt, G, "Client Co", recipient, place, hsn, kind, pricing, amount, original, note)
        rev = supply.preview(self.path, *args)
        supply.save(self.path, args, rev)
        return rev

    def test_inward_gst_rcm_blocked_credit_and_specific_unit_cess(self):
        """Regular inward ITC, RCM liability+ITC, Sec 17(5) blocked credit, and specific-unit cess."""
        # Regular inward GST 18% intra-state ₹10,000 -> CGST ₹900, SGST ₹900, Input ITC eligible.
        r1 = itax.record_inward_gst(
            self.path, "INW-1", "2025-04-05", G, "Vendor One", "Rent", "V-101", "27", "9983", "10000",
            supplier_gstin=G_SUP,
        )
        self.assertTrue(r1["itc_eligible"])
        self.assertEqual(r1["cgst_paise"], 90000)
        self.assertEqual(r1["sgst_paise"], 90000)
        self.assertEqual(r1["total_paise"], 1180000)

        # RCM inward (inter-state ₹5,000 @ 18% IGST = ₹900).
        r2 = itax.record_inward_gst(
            self.path, "INW-RCM", "2025-04-06", G, "Vendor Two", "Rent", "V-102", "29", "9983", "5000",
            supplier_type="Unregistered", rcm=True,
        )
        self.assertTrue(r2["rcm"])
        self.assertTrue(r2["itc_eligible"])
        self.assertEqual(r2["igst_paise"], 90000)

        # Sec 17(5) blocked credit + specific-unit cess (2 units * ₹500 = ₹1,000 extra cess).
        r3 = itax.record_inward_gst(
            self.path, "INW-BLK", "2025-04-07", G, "Vendor One", "Rent", "V-103", "27", "8703", "10000",
            supplier_gstin=G_SUP, qty="2", specific_cess="500", blocked_17_5=True,
        )
        self.assertFalse(r3["itc_eligible"])
        self.assertEqual(r3["cess_paise"], 150000 + 100000)  # 15% ad valorem + 2 * ₹500 specific

        with b.transaction(self.path) as db:
            bals = op.balances(db, "2025-04-30")
            # Vendor Two credited taxable base ONLY under RCM (₹5,000).
            self.assertEqual(-bals["vendor two"], 500000)
            self.assertEqual(-bals["rcm output igst"], 90000)
            # Input CGST/SGST only from INW-1 (INW-BLK was blocked -> capitalized to Rent).
            self.assertEqual(bals["input cgst"], 90000)
            self.assertEqual(bals["input sgst"], 90000)
            self.assertEqual(bals["input igst"], 90000)

    def test_export_sez_with_payment_and_partial_advance_adjustment(self):
        """Export/SEZ with payment compute IGST; partial advance splits across two invoices cleanly."""
        # Export with payment -> IGST 18% on ₹10,000 = ₹1,800.
        exp = self._post_supply("EXP-1", "2025-04-05", "Export with payment", "10000", recipient="", place="96", note="SB-001")
        self.assertEqual(exp["parts"], [1000000, 0, 0, 180000, 0])

        # SEZ with payment in SAME state (27) still charges IGST (never CGST/SGST)!
        sez = self._post_supply("SEZ-1", "2025-04-06", "SEZ with payment", "5000", recipient=G_SUP, place="27", note="SEZ-AUTH-1")
        self.assertEqual(sez["parts"], [500000, 0, 0, 90000, 0])

        # Advance of ₹11,800 (base ₹10,000 + CGST ₹900 + SGST ₹900) received via Bank.
        adv_args = ("ADV-1", "2025-04-01", G, "Client Co", G, "27", "9983", "Advance", "Exclusive", "10000", "", "")
        supply.save(self.path, adv_args, supply.preview(self.path, *adv_args), bank="Bank")

        # Two taxable invoices of ₹5,900 each.
        self._post_supply("INV-1", "2025-04-10", "Taxable", "5000")
        self._post_supply("INV-2", "2025-04-12", "Taxable", "5000")

        # Adjust ₹5,900 partially against INV-1 -> ₹5,900 remains on ADV-1!
        a1 = itax.apply_partial_advance(self.path, "ADJ-1", "2025-04-11", "ADV-1", "INV-1", "5900")
        self.assertEqual(a1["remaining_total_paise"], 590000)

        # Cannot over-adjust beyond remaining ₹5,900.
        with self.assertRaises(ValueError):
            itax.apply_partial_advance(self.path, "ADJ-BAD", "2025-04-13", "ADV-1", "INV-2", "6000")

        # Adjust remaining ₹5,900 against INV-2 -> ₹0 remains.
        a2 = itax.apply_partial_advance(self.path, "ADJ-2", "2025-04-13", "ADV-1", "INV-2", "5900")
        self.assertEqual(a2["remaining_total_paise"], 0)
        with b.transaction(self.path) as db:
            self.assertEqual(op.balances(db, "2025-04-30")["customer advances"], 0)

    def test_composition_cmp08_and_gstr1_gstr1a_official_json_export(self):
        """GSTR-1 classifies B2B/B2CL/B2CS/EXP/SEZ/HSN; GSTR-1A delta & Composition CMP-08 compute accurately."""
        self._post_supply("B2B-1", "2025-04-05", "Taxable", "10000", recipient=G_SUP, place="27")
        self._post_supply("B2CL-1", "2025-04-06", "Taxable", "150000", recipient="", place="29")
        self._post_supply("B2CS-1", "2025-04-07", "Taxable", "2000", recipient="", place="27")
        self._post_supply("EXP-2", "2025-04-08", "Export with payment", "10000", recipient="", place="96", note="SB-002")

        g1 = itax.export_gstr1_json(self.path, G, "2025-04")
        payload = g1["payload"]
        self.assertEqual(payload["fp"], "042025")
        self.assertEqual(len(payload["b2b"]), 1)
        self.assertEqual(len(payload["b2cl"]), 1)
        self.assertEqual(len(payload["b2cs"]), 1)
        self.assertEqual(len(payload["exp"]), 1)
        self.assertEqual(len(g1["sha256"]), 64)

        # GSTR-1A amendment delta vs empty/partial GSTR-1 snapshot.
        delta = itax.prepare_gstr1a_delta(self.path, G, "2025-04")
        self.assertEqual(delta["count"], 4)

        # Composition company CMP-08 check (1% Trader = 0.5% CGST + 0.5% SGST, zero ITC).
        comp_path = Path(self.tmp.name) / "comp.lakeside"
        lb.setup(comp_path, "Comp Trader", "2025-04-01")
        with b.transaction(comp_path, True) as db:
            lb.insert_account(db, "Walkin", "Customers")
        supply.registration(comp_path, G, "2025-04-01", "Composition")
        supply.rate(comp_path, "9983", "2025-04-01", "0", "0", "Comp")
        args = ("CS-1", "2025-04-10", G, "Walkin", "", "27", "9983", "Composition", "Exclusive", "100000", "", "")
        supply.save(comp_path, args, supply.preview(comp_path, *args))
        cmp08 = itax.composition_cmp08(comp_path, G, 2025, "Q1", "Trader")
        self.assertEqual(cmp08["outward_cgst_paise"], 50000)   # 0.5% of ₹1,00,000
        self.assertEqual(cmp08["outward_sgst_paise"], 50000)
        self.assertEqual(cmp08["itc_allowed_paise"], 0)

    def test_gstr3b_statutory_itc_offset_order_rcm_cash_only_and_2b_reconciliation(self):
        """Strict Sec 49 / Rule 88A offset order + RCM paid 100% in cash + GSTR-2B matched-only ITC."""
        # Case 1: IGST credit MUST be exhausted first (IGST->IGST, then CGST, then SGST).
        res = itax.calculate_itc_offset(
            outward_liab=dict(igst=50000, cgst=60000, sgst=60000, cess=10000),
            rcm_liab=dict(igst=0, cgst=20000, sgst=20000, cess=0),
            itc_avail=dict(igst=100000, cgst=40000, sgst=40000, cess=5000),
        )
        # IGST ITC 1000 -> 500 to IGST, 500 to CGST (exhausted -> remaining CGST liab 100, SGST liab 600).
        # Then CGST ITC 400 -> 100 to CGST (remaining 300 CGST ITC CANNOT pay SGST!).
        # Then SGST ITC 400 -> 400 to SGST (remaining SGST liab 200 cash!).
        # Cess ITC 50 -> 50 to Cess (remaining Cess 50 cash!).
        # RCM 400 -> 100% cash!
        self.assertEqual(res["breakdown"]["igst_to_igst"], 50000)
        self.assertEqual(res["breakdown"]["igst_to_cgst"], 50000)
        self.assertEqual(res["breakdown"]["cgst_to_cgst"], 10000)
        self.assertEqual(res["cash_outward"]["sgst"], 20000)
        self.assertEqual(res["cash_outward"]["cess"], 5000)
        self.assertEqual(res["cash_rcm"], dict(igst=0, cgst=20000, sgst=20000, cess=0))
        self.assertEqual(res["closing_itc"]["cgst"], 30000)  # unused CGST cannot offset SGST!

        # Case 2: End-to-end GSTR-3B JSON with outward supply + RCM inward.
        self._post_supply("S-3B", "2025-04-05", "Taxable", "10000", recipient=G_SUP, place="27")
        itax.record_inward_gst(
            self.path, "RCM-3B", "2025-04-06", G, "Vendor Two", "Rent", "R-1", "29", "9983", "5000",
            supplier_type="Unregistered", rcm=True,
        )
        # Unmatched / unreviewed GSTR-2B rows MUST NOT be auto-claimed.
        g3b = itax.export_gstr3b_json(self.path, G, "2025-04")
        t4 = g3b["payload"]["table_4"]
        self.assertEqual(t4["a3_rcm_itc"]["igst"], 90000)
        self.assertEqual(t4["a5_other_eligible_itc"]["cgst"], 0)
        # Cash RCM must equal ₹900 even though IGST ITC of ₹900 is available!
        self.assertEqual(g3b["payload"]["table_6_1_payment"]["cash_rcm"]["igst"], 90000)

        rep2b = itax.gstr2b_itc_report(self.path, G, "2025-04")
        self.assertEqual(rep2b["eligible_itc_paise"], 0)

    def test_shared_tds_challan_certificate_pdf_and_fvu_return_validation(self):
        """Shared bank challan across two TDS entries, Form 16A PDF, and validated NSDL FVU caret file."""
        with b.transaction(self.path, True) as db:
            b._record(db, "PUR-1", "2025-04-05", "Purchase 1", [("Rent", 5000000), ("Vendor One", -5000000)])
            db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='pur-1'), 'Purchase')")
            b._record(db, "PUR-2", "2025-04-06", "Purchase 2", [("Rent", 4000000), ("Vendor Two", -4000000)])
            db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='pur-2'), 'Purchase')")

        wh.rule(self.path, "194I", "TDS", TAN, "194I", "2025-04-01", "0", "10", "Per transaction", "IT Act")
        a1 = ("TDS-1", "2025-04-05", "194I", "Vendor One", PAN1, "PUR-1", "50000")
        a2 = ("TDS-2", "2025-04-06", "194I", "Vendor Two", PAN2, "PUR-2", "40000")
        wh.post(self.path, a1, wh.preview(self.path, *a1))
        wh.post(self.path, a2, wh.preview(self.path, *a2))

        # Pay BOTH TDS entries (₹5,000 + ₹4,000 = ₹9,000) using ONE shared challan!
        ch = itax.pay_shared_challan(
            self.path, "CH-SHARED-1", "2025-04-30", "Bank", "0123456", "00042",
            [("TDS-1", "5000"), ("TDS-2", "4000")],
        )
        self.assertEqual(ch["total_paise"], 900000)
        self.assertEqual(ch["count"], 2)

        # Both entries now show paid == tax_due and accept certificates.
        wh.certificate(self.path, "TDS-1", "CERT-001", "2025-05-05")
        pdf = itax.render_tax_certificate_pdf(self.path, "TDS-1")
        self.assertTrue(pdf.startswith(b"%PDF-"))

        # Export & validate FVU caret-delimited file.
        fvu = itax.export_tds_fvu_file(self.path, "2025-Q1", TAN, "TDS")
        self.assertTrue(fvu["validation"]["valid"], fvu["validation"]["issues"])
        self.assertEqual(fvu["challan_count"], 1)
        self.assertEqual(fvu["deductee_count"], 2)
        self.assertIn("^CD^", fvu["fvu_text"])
        self.assertIn("^DD^", fvu["fvu_text"])

        # Corrupting DD amount must fail validator.
        bad = itax.validate_tds_fvu_text(fvu["fvu_text"].replace("5000.00", "4999.00", 1))
        self.assertFalse(bad["valid"])

    def test_msme_sec15_sec16_43bh_form1_schedule_iii_and_statutory_audit_pack(self):
        """MSME Sec 15 (max 45d), Sec 16 compound interest, 43B(h), Form-1, Schedule III balance & Form 3CD/11(g)."""
        # Written agreement > 45 days must be rejected (Sec 15).
        with self.assertRaises(ValueError):
            sr.set_msme_terms(self.path, "Vendor One", "UDYAM-MH-01-0000001", "Micro", written_agreement=True, agreement_days=60)

        sr.set_msme_terms(self.path, "Vendor One", "UDYAM-MH-01-0000001", "Micro", written_agreement=True, agreement_days=30)
        with b.transaction(self.path, True) as db:
            b._record(db, "OPEN-CAP", "2025-04-01", "Capital", [("Bank", 50000000), ("Capital", -50000000)])
            b._record(db, "MSME-BILL-1", "2025-04-01", "Micro supplier bill", [("Rent", 10000000), ("Vendor One", -10000000)])
            db.execute("INSERT INTO voucher_kind VALUES((SELECT seq FROM journal WHERE ref='msme-bill-1'), 'Purchase')")

        # On 2025-06-30: bill is 90 days old -> 60 days overdue past 30-day agreement -> Sec 16 interest + 43B(h) + Form-1!
        msme = sr.msme_compliance_report(self.path, "2025-06-30", rbi_bank_rate="6.50")
        self.assertEqual(msme["total_msme_payable_paise"], 10000000)
        self.assertEqual(msme["total_43bh_disallowed_paise"], 10000000)
        self.assertGreater(msme["total_sec16_interest_paise"], 300000)  # ~₹3,276 compound 2 months @ 19.5% p.a.
        self.assertEqual(msme["form1_count"], 1)
        self.assertIn("UDYAM-MH-01-0000001", msme["form1_csv"])

        # Schedule III Division I balances identically and classifies Micro/Small trade payables separately.
        s3 = sr.schedule_iii_statements(self.path, "2025-04-01", "2026-03-31")
        self.assertTrue(s3["balance_sheet"]["balanced"])
        self.assertEqual(
            s3["balance_sheet"]["total_assets_paise"],
            s3["balance_sheet"]["total_equity_liabilities_paise"],
        )
        self.assertEqual(
            s3["balance_sheet"]["equity_and_liabilities"]["Trade payables — Micro & Small"],
            10000000,
        )

        # Statutory audit pack (Form 3CD Clauses 22, 26, 34(a), 44 + MCA Rule 11(g) + Ed25519 signature).
        pack = sr.statutory_audit_pack(self.path, 2025, sign=True)
        self.assertTrue(pack["mca_rule_11g"]["audit_chain_valid"])
        self.assertTrue(pack["schedule_iii_summary"]["balanced"])
        self.assertGreater(pack["form_3cd"]["clause_22_msme"]["sec16_interest_paise"], 0)
        self.assertEqual(pack["signature"]["algorithm"], "Ed25519")

    def test_schema_v6_upgrade_and_reversible_rollback(self):
        """Schema v6 -> v5 rollback blocks on v6 data and succeeds cleanly when empty."""
        with b.transaction(self.path) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)

        sr.set_msme_terms(self.path, "Vendor One", "UDYAM-MH-01-0000009", "Small")
        with self.assertRaises(ValueError):
            migrations.rollback(self.path, target_version=5, reason="Block check")

        empty = Path(self.tmp.name) / "empty6.lakeside"
        lb.setup(empty, "Empty v6", "2025-04-01")
        migrations.rollback(empty, target_version=5, reason="Clean rollback")
        with b.transaction(empty) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 5)
        ctl.verify(empty)
        with b.transaction(empty, True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], b.SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
