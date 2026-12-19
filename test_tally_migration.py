"""End-to-end checks against fresh, disposable company files."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import commerce
import controls
import local_books
import tally_migration as tm
from test_phase7 import SAMPLE_TALLY_XML


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "new.lakeside"
        self.masters = self.target.with_name("masters.xml")
        self.tx = self.target.with_name("transactions.xml")
        masters, tx = SAMPLE_TALLY_XML.split('<VOUCHER VCHTYPE="Sales">')
        self.masters.write_text(
            masters + "</TALLYMESSAGE></DATA></BODY></ENVELOPE>", encoding="utf-16"
        )
        self.tx.write_text(
            '<ENVELOPE><BODY><DATA><TALLYMESSAGE><VOUCHER VCHTYPE="Sales">' + tx
        )
        self.files = (self.masters, self.tx)

    def migrate(self, **kwargs):
        return tm.execute_tally_migration(
            self.files, self.target, "Demo", "2025-04-01", **kwargs
        )

    def test_split_and_overlapping_files(self):
        self.files += (self.tx, self.masters)
        preview = tm.preview_tally_migration(self.files)
        self.assertFalse(preview["blockers"])
        rep = self.migrate(expected_fingerprint=preview["fingerprint"])
        self.assertEqual(rep["counts"]["imported_vouchers"], 3)
        self.assertEqual(rep["status"], "Review required")
        self.assertEqual(rep["source_trial_balance"]["hdfc bank"], 2800000)
        self.assertEqual(rep["destination_trial_balance"]["hdfc bank"], 2800000)
        rows, _ = commerce.reconcile(self.target, "HDFC Bank", "2025-04-30", 0)
        self.assertEqual([r[4] for r in rows if r[2] == "rcpt-201"], ["2025-04-16"])
        controls.verify(self.target)

    def test_same_day_receipt_before_invoice(self):
        self.tx.write_text(
            self.tx.read_text()
            .replace("20250415", "20250410")
            .replace("RCPT-201", "A-1")
        )
        self.assertEqual(self.migrate()["counts"]["applied_allocations"], 1)

    def test_do_not_infer_clearance_or_clip_payment(self):
        self.tx.write_text(
            self.tx.read_text()
            .replace("BANKERSDATE", "INSTRUMENTDATE")
            .replace("6000.00", "12000.00")
        )
        r = self.migrate()
        self.assertEqual(r["counts"]["applied_allocations"], 0)
        self.assertIn("unmatched allocation", " ".join(r["warnings"]))
        rows, _ = commerce.reconcile(self.target, "HDFC Bank", "2025-04-30", 0)
        self.assertFalse(any(r[4] for r in rows))

    def test_no_suspense_or_guessing(self):
        data = self.masters.read_text(encoding="utf-16")
        for old, new, reason in [
            ("30000.00", "30000.01", "Opening balances"),
            ("Sundry Debtors", "Unmapped", "Unknown group"),
            ("HDFC Bank", "Other Bank", "Include ledger"),
        ]:
            self.masters.write_text(data.replace(old, new))
            with self.assertRaisesRegex(ValueError, reason):
                self.migrate()
            self.assertFalse(self.target.exists())

    def test_changed_source_and_conflicts(self):
        fingerprint = tm.preview_tally_migration(self.files)["fingerprint"]
        old = self.target.with_name("old.xml")
        old.write_bytes(self.tx.read_bytes())
        self.tx.write_text(self.tx.read_text().replace("3000.00", "3400.00"))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.migrate(expected_fingerprint=fingerprint)
        self.files += (old,)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            self.migrate()
        self.assertFalse(self.target.exists())

    def test_mixed_companies_and_empty_exports(self):
        self.tx.write_text("<DATA/>")
        with self.assertRaisesRegex(ValueError, "no supported"):
            self.migrate()
        self.tx.write_text(
            SAMPLE_TALLY_XML.replace(
                "<BODY>",
                "<BODY><SVCURRENTCOMPANY>A</SVCURRENTCOMPANY><SVCURRENTCOMPANY>B</SVCURRENTCOMPANY>",
            )
        )
        with self.assertRaisesRegex(ValueError, "different companies"):
            self.migrate()

    def test_destination_created_during_verification(self):
        verify = controls.verify

        def concurrent(path):
            verify(path)
            self.target.write_bytes(b"original")

        with patch.object(controls, "verify", concurrent), self.assertRaises(
            FileExistsError
        ):
            self.migrate()
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertFalse(list(self.target.parent.glob(".tally_mig*")))

    def test_native_json_and_nested_invoice(self):
        self.tx.write_text(
            json.dumps(
                {
                    "voucher": [
                        {
                            "vouchertypename": "Sales",
                            "date": "20250420",
                            "vouchernumber": "100",
                            "ledgerentries": [
                                {"ledgername": "Acme Corp", "amount": -500}
                            ],
                            "allinventoryentries": [
                                {
                                    "stockitemname": "Paper Ream",
                                    "actualqty": "1 reams",
                                    "amount": 500,
                                    "accountingallocations": [
                                        {"ledgername": "Design Revenue", "amount": 500}
                                    ],
                                }
                            ],
                        }
                    ]
                }
            )
        )
        r = self.migrate()
        self.assertEqual(r["destination_trial_balance"]["acme corp"], 550000)
        self.assertEqual(r["destination_trial_balance"]["design revenue"], -50000)

    def test_master_classification_overrides_starter_chart(self):
        self.masters.write_text(
            '<DATA><LEDGER NAME="Bank"><PARENT>Secured Loans</PARENT></LEDGER></DATA>'
        )
        self.files = (self.masters,)
        self.migrate(mode="opening_only")
        self.assertEqual(local_books.chart(self.target)[-1]["Bank"], "Loans")
