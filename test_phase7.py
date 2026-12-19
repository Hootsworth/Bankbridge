"""Phase 7 tests: guided TallyPrime XML/JSON migration & quarantine, working-file vault,
granular permissions, backup scheduling & retention, disaster recovery rehearsal,
Ed25519 signed update manifests (stable/LTS), 100k-voucher benchmark, and schema v9 rollback.
"""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile

import books as b
import controls as ctl
import local_books as lb
import migrations
import operations as op
import performance_tools as perf
import security_ops as sec
import tally_migration as tm

SAMPLE_TALLY_XML = """<?xml version="1.0" encoding="utf-8"?>
<ENVELOPE>
  <BODY>
    <DATA>
      <TALLYMESSAGE>
        <GROUP NAME="Regional Debtors">
          <PARENT>Sundry Debtors</PARENT>
        </GROUP>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <LEDGER NAME="Acme Corp">
          <PARENT>Regional Debtors</PARENT>
          <OPENINGBALANCE>-5000.00</OPENINGBALANCE>
          <PARTYGSTIN>27AAPFU0939F1ZV</PARTYGSTIN>
          <LEDSTATENAME>Maharashtra</LEDSTATENAME>
          <ADDRESS.LIST>
            <ADDRESS>101 MG Road, Mumbai</ADDRESS>
          </ADDRESS.LIST>
        </LEDGER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <LEDGER NAME="HDFC Bank">
          <PARENT>Bank Accounts</PARENT>
          <OPENINGBALANCE>-25000.00</OPENINGBALANCE>
        </LEDGER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <LEDGER NAME="Owner Capital">
          <PARENT>Capital Account</PARENT>
          <OPENINGBALANCE>30000.00</OPENINGBALANCE>
        </LEDGER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <LEDGER NAME="Design Revenue">
          <PARENT>Sales Accounts</PARENT>
          <OPENINGBALANCE>0.00</OPENINGBALANCE>
        </LEDGER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <LEDGER NAME="Office Rent">
          <PARENT>Indirect Expenses</PARENT>
          <OPENINGBALANCE>0.00</OPENINGBALANCE>
        </LEDGER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <COSTCENTRE NAME="Mumbai Studio">
          <PARENT>Primary</PARENT>
        </COSTCENTRE>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <GODOWN NAME="Main Warehouse">
          <PARENT>Primary</PARENT>
        </GODOWN>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <STOCKITEM NAME="Paper Ream">
          <BASEUNITS>reams</BASEUNITS>
          <OPENINGBALANCE>20 reams</OPENINGBALANCE>
          <OPENINGVALUE>-4000.00</OPENINGVALUE>
          <HSNCODE>4802</HSNCODE>
        </STOCKITEM>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Sales">
          <DATE>20250410</DATE>
          <VOUCHERNUMBER>INV-101</VOUCHERNUMBER>
          <GUID>guid-inv-101</GUID>
          <NARRATION>Design retainer</NARRATION>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Acme Corp</LEDGERNAME>
            <AMOUNT>-10000.00</AMOUNT>
            <BILLALLOCATIONS.LIST>
              <NAME>INV-101</NAME>
              <BILLTYPE>New Ref</BILLTYPE>
              <AMOUNT>-10000.00</AMOUNT>
            </BILLALLOCATIONS.LIST>
          </ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Design Revenue</LEDGERNAME>
            <AMOUNT>10000.00</AMOUNT>
            <COSTCENTREALLOCATIONS.LIST>
              <NAME>Mumbai Studio</NAME>
              <AMOUNT>10000.00</AMOUNT>
            </COSTCENTREALLOCATIONS.LIST>
          </ALLLEDGERENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Receipt">
          <DATE>20250415</DATE>
          <VOUCHERNUMBER>RCPT-201</VOUCHERNUMBER>
          <GUID>guid-rcpt-201</GUID>
          <NARRATION>Partial payment</NARRATION>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>HDFC Bank</LEDGERNAME>
            <AMOUNT>-6000.00</AMOUNT>
            <BANKALLOCATIONS.LIST>
              <BANKERSDATE>20250416</BANKERSDATE>
              <INSTRUMENTNUMBER>UTR12345</INSTRUMENTNUMBER>
            </BANKALLOCATIONS.LIST>
          </ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Acme Corp</LEDGERNAME>
            <AMOUNT>6000.00</AMOUNT>
            <BILLALLOCATIONS.LIST>
              <NAME>INV-101</NAME>
              <BILLTYPE>Agst Ref</BILLTYPE>
              <AMOUNT>6000.00</AMOUNT>
            </BILLALLOCATIONS.LIST>
          </ALLLEDGERENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Payment">
          <DATE>20250420</DATE>
          <VOUCHERNUMBER>PAY-301</VOUCHERNUMBER>
          <GUID>guid-pay-301</GUID>
          <NARRATION>April rent</NARRATION>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Office Rent</LEDGERNAME>
            <AMOUNT>-3000.00</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>HDFC Bank</LEDGERNAME>
            <AMOUNT>3000.00</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Memorandum">
          <DATE>20250421</DATE>
          <VOUCHERNUMBER>MEMO-999</VOUCHERNUMBER>
          <GUID>guid-memo-999</GUID>
          <NARRATION>Future quote memo</NARRATION>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Acme Corp</LEDGERNAME>
            <AMOUNT>-500.00</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
          <ALLLEDGERENTRIES.LIST>
            <LEDGERNAME>Design Revenue</LEDGERNAME>
            <AMOUNT>500.00</AMOUNT>
          </ALLLEDGERENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>
    </DATA>
  </BODY>
</ENVELOPE>
"""


class Phase7Tests(unittest.TestCase):
    def _make_company(self, td, name="Acme Books", start="2025-04-01"):
        p = Path(td) / "company.lakeside"
        lb.setup(p, name, start)
        return p

    def test_migration_excludes_inactive_invalid_and_incomplete_vouchers(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "export.xml"
            for change in ("<ISCANCELLED>Yes</ISCANCELLED>", "<ISOPTIONAL>Yes</ISOPTIONAL>",
                           "<ALLLEDGERENTRIES.LIST><AMOUNT>1</AMOUNT></ALLLEDGERENTRIES.LIST>"):
                source.write_text(SAMPLE_TALLY_XML.replace("<GUID>guid-pay", change + "<GUID>guid-pay"))
                preview = tm.preview_tally_migration(source)
                self.assertEqual(preview["counts"]["ready_vouchers"], 2)
                self.assertEqual(preview["counts"]["quarantined_vouchers"], 2)
            source.write_text(SAMPLE_TALLY_XML.replace("-3000.00", "bad"))
            self.assertEqual(tm.preview_tally_migration(source)["counts"]["ready_vouchers"], 2)

            voucher = {"type": "Payment", "ref": "1", "date": "20250401",
                       "lines": [{"ledger": "Rent", "amount": "10"},
                                 {"ledger": "Bank", "amount": "-10"}]}
            bad = [{"date": "20250229"}, {"cancelled": True}, {"optional": "YES"},
                   {"lines": [{}]}, {"lines": [{"ledger": "Rent", "amount": "bad"}]},
                   {"lines": [{"ledger": name, "amount": 0} for name in ("Rent", "Bank")]}]
            source.write_text(json.dumps({"vouchers": [voucher | change for change in bad]
                                           + [voucher | {"guid": f"same-prefix-{i}"} for i in range(3)]}))
            result = tm.execute_tally_migration(source, Path(td) / "new.lakeside", "Demo", "2025-04-01")
            self.assertEqual(result["counts"]["imported_vouchers"], 3)
            self.assertEqual(len(result["quarantined"]), len(bad))
            self.assertTrue(result["trial_balance_match"])

    def test_retention_preserves_replaced_archive_and_last_valid_backup(self):
        with tempfile.TemporaryDirectory() as td:
            company = self._make_company(Path(td))
            sec.configure_backup_schedule(company, "daily", Path(td) / "copies", retention_count=2)
            def run():
                return Path(sec.run_scheduled_backup(company, "BackupStrongPass!2026")["backup_path"])
            first, replaced = run(), run()
            replaced.write_bytes(b"unrelated replacement")
            run()
            self.assertTrue(first.exists())
            run()
            self.assertFalse(first.exists())
            self.assertEqual(replaced.read_bytes(), b"unrelated replacement")

    def test_tally_xml_json_migration_and_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            # Proprietary backups must be rejected with clear export instructions.
            raw_900 = td / "Company.900"
            raw_900.write_bytes(b"\x00\x01\x02TALLY")
            with self.assertRaisesRegex(ValueError, "Alt\\+E"):
                tm.detect_source_format(raw_900)

            zip_900 = td / "backup.zip"
            with zipfile.ZipFile(zip_900, "w") as zf:
                zf.writestr("10001/Company.900", b"binary")
            with self.assertRaisesRegex(ValueError, "Alt\\+E"):
                tm.detect_source_format(zip_900)

            # XML preview + full_history execution
            xml_path = td / "tally_export.xml"
            xml_path.write_text(SAMPLE_TALLY_XML, encoding="utf-8")
            preview = tm.preview_tally_migration(xml_path, mode="full_history")
            self.assertEqual(preview["source_format"], "tally_xml")
            self.assertEqual(preview["counts"]["ready_vouchers"], 3)
            self.assertEqual(preview["counts"]["quarantined_vouchers"], 1)
            self.assertEqual(preview["opening_difference_paise"], 0)
            self.assertEqual(preview["quarantined"][0]["source_ref"], "MEMO-999")

            dest_xml = td / "migrated_xml.lakeside"
            rep = tm.execute_tally_migration(
                xml_path, dest_xml, "Migrated Co", "2025-04-01", mode="full_history"
            )
            self.assertTrue(rep["trial_balance_match"])
            self.assertEqual(rep["discrepancies"], [])
            self.assertEqual(rep["counts"]["imported_vouchers"], 3)
            self.assertEqual(rep["counts"]["quarantined_vouchers"], 1)
            self.assertEqual(rep["counts"]["applied_allocations"], 1)
            self.assertTrue(rep["bank_comparison"]["hdfc bank"]["match"])
            self.assertEqual(
                rep["bank_comparison"]["hdfc bank"]["destination_paise"], 2800000
            )
            ctl.verify(dest_xml)

            runs = tm.list_migration_runs(dest_xml)
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["quarantined_count"], 1)

            # JSON opening_only execution
            json_path = td / "tally_export.json"
            json_path.write_text(
                json.dumps(
                    {
                        "groups": [
                            {"name": "Trade Debtors", "parent": "Sundry Debtors"}
                        ],
                        "ledgers": [
                            {
                                "name": "Beta Ltd",
                                "parent": "Trade Debtors",
                                "opening_paise": 100000,
                            },
                            {
                                "name": "Owner Eq",
                                "parent": "Capital Account",
                                "opening_paise": -100000,
                            },
                        ],
                        "vouchers": [
                            {
                                "ref": "JRN-1",
                                "voucher_type": "Journal",
                                "date": "2025-04-05",
                                "lines": [
                                    {"ledger": "Beta Ltd", "amount_paise": 50000},
                                    {"ledger": "Owner Eq", "amount_paise": -50000},
                                ],
                            },
                            {
                                "ref": "BAD-1",
                                "voucher_type": "Reversing Journal",
                                "date": "2025-04-06",
                                "lines": [],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            dest_json = td / "migrated_json.lakeside"
            jrep = tm.execute_tally_migration(
                json_path, dest_json, "JSON Co", "2025-04-01", mode="opening_only"
            )
            self.assertTrue(jrep["trial_balance_match"])
            self.assertEqual(jrep["counts"]["imported_vouchers"], 0)
            self.assertEqual(jrep["counts"]["quarantined_vouchers"], 1)
            ctl.verify(dest_json)

            # Rollback leaves no partial file when a voucher precedes start_date.
            bad_dest = td / "should_not_exist.lakeside"
            with self.assertRaises(ValueError):
                tm.execute_tally_migration(
                    xml_path, bad_dest, "Bad Start", "2025-05-01", mode="full_history"
                )
            self.assertFalse(bad_dest.exists())

    def test_working_file_vault_and_granular_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            p = self._make_company(td)
            b.post(
                p,
                [
                    {
                        "ref": "v-1",
                        "date": "2025-04-02",
                        "memo": "Opening",
                        "lines": [
                            ("bank", "Dr", "10000.00"),
                            ("capital", "Cr", "10000.00"),
                        ],
                    }
                ],
            )
            pw = "StrongVaultPass!2026"
            vpath = td / "company.lsvault"
            res = sec.encrypt_working_file(
                p, pw, vault_path=vpath, remove_plaintext=True, iterations=50000
            )
            self.assertTrue(vpath.exists())
            self.assertFalse(p.exists())
            self.assertTrue(res["plaintext_removed"])

            # Wrong password fails cleanly.
            with self.assertRaises(ValueError):
                sec.unlock_working_file(vpath, "WrongPassword!999", td / "bad.lakeside")

            # 1-byte ciphertext tamper fails cleanly.
            tampered = td / "tampered.lsvault"
            raw = bytearray(vpath.read_bytes())
            raw[-1] ^= 0xFF
            tampered.write_bytes(bytes(raw))
            with self.assertRaises(ValueError):
                sec.unlock_working_file(tampered, pw, td / "bad2.lakeside")

            # Unlock back and verify intact balances.
            restored = sec.unlock_working_file(vpath, pw, p)
            self.assertTrue(restored.exists())
            with b.transaction(p) as db:
                self.assertEqual(op.balances(db, "2025-12-31")["bank"], 1000000)

            # Granular module & amount permissions.
            ctl.user(p, "owner1", "Owner", "OwnerStrongPass!1")
            ctl.user(p, "clerk1", "Bookkeeper", "ClerkStrongPass!1")
            sec.set_granular_permission(
                p,
                "clerk1",
                "invoicing",
                can_read=True,
                can_write=True,
                can_approve=False,
                max_amount_paise=500000,
            )
            sec.set_granular_permission(
                p,
                "clerk1",
                "payroll",
                can_read=False,
                can_write=False,
                can_approve=False,
            )
            self.assertTrue(
                sec.check_granular_permission(p, "clerk1", "invoicing", "write", 400000)
            )
            with self.assertRaises(PermissionError):
                sec.check_granular_permission(p, "clerk1", "invoicing", "write", 600000)
            with self.assertRaises(PermissionError):
                sec.check_granular_permission(
                    p, "clerk1", "invoicing", "approve", 10000
                )
            with self.assertRaises(PermissionError):
                sec.check_granular_permission(p, "clerk1", "payroll", "write", 10000)
            # Owner retains full access.
            self.assertTrue(
                sec.check_granular_permission(
                    p, "owner1", "payroll", "approve", 99999999
                )
            )

    def test_backup_scheduler_retention_and_disaster_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            p = self._make_company(td)
            b.post(
                p,
                [
                    {
                        "ref": "dr-1",
                        "date": "2025-04-02",
                        "memo": "Seed",
                        "lines": [
                            ("bank", "Dr", "5000.00"),
                            ("capital", "Cr", "5000.00"),
                        ],
                    }
                ],
            )
            bdir = td / "backups"
            pw = "BackupStrongPass!2026"
            sec.configure_backup_schedule(p, "daily", bdir, retention_count=2)
            bdir.mkdir()
            unrelated = bdir / "another-company.lsbak"
            unrelated.write_bytes(b"keep this file")
            r1 = sec.run_scheduled_backup(p, pw)
            r2 = sec.run_scheduled_backup(p, pw)
            r3 = sec.run_scheduled_backup(p, pw)
            self.assertTrue(r3["verified"])
            self.assertEqual(len(r3["pruned_files"]), 1)
            remaining = sorted(x.name for x in bdir.glob("*.lsbak") if x != unrelated)
            self.assertEqual(unrelated.read_bytes(), b"keep this file")
            self.assertEqual(len(remaining), 2)
            self.assertIn(Path(r2["backup_path"]).name, remaining)
            self.assertIn(Path(r3["backup_path"]).name, remaining)
            self.assertNotIn(Path(r1["backup_path"]).name, remaining)
            info = sec.list_backup_runs(p)
            self.assertEqual(len(info["runs"]), 3)

            # End-to-end disaster recovery rehearsal.
            dr = sec.rehearse_disaster_recovery(p, pw, td / "dr_work")
            self.assertTrue(dr["passed"])
            self.assertTrue(dr["corruption_detected"])
            self.assertTrue(dr["trial_balance_match"])
            self.assertTrue(dr["audit_chain_valid"])
            self.assertTrue(dr["interrupted_update_safe"])

            # SQLite dump salvage recovery path on a readable copy.
            salvaged = td / "salvaged.lakeside"
            sal = sec.recover_corrupted_database(p, salvaged)
            self.assertTrue(sal["recovered"])
            self.assertEqual(sal["method"], "sqlite_dump_salvage")
            ctl.verify(salvaged)

    def test_signed_update_manifests_and_lts_channel(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            archive = td / "Lakeside-Linux-x64.tar.gz"
            archive.write_bytes(b"fake-release-archive-bytes-v6.6.0")
            sha = hashlib.sha256(archive.read_bytes()).hexdigest()
            priv_pem, pub_pem = sec.generate_release_signing_keypair()
            _, other_pub = sec.generate_release_signing_keypair()

            manifest = sec.sign_update_manifest(
                "6.6.0",
                "lts",
                [{"name": archive.name, "sha256": sha, "size": archive.stat().st_size}],
                priv_pem,
                min_schema_version=2,
                notes="LTS security build",
            )
            ok = sec.verify_update_manifest(
                manifest, pub_pem, archive_path=archive, expected_asset=archive.name
            )
            self.assertTrue(ok["valid"])
            self.assertEqual(ok["channel"], "lts")
            self.assertTrue(ok["archive_verified"])

            # Tampered version fails signature verification.
            bad_ver = dict(manifest, version="6.6.1")
            with self.assertRaises(ValueError):
                sec.verify_update_manifest(bad_ver, pub_pem)

            # Wrong public key fails verification.
            with self.assertRaises(ValueError):
                sec.verify_update_manifest(manifest, other_pub)

            # Tampered archive bytes fail SHA-256 check.
            archive.write_bytes(b"corrupted-archive-bytes")
            with self.assertRaises(ValueError):
                sec.verify_update_manifest(manifest, pub_pem, archive_path=archive)

    def test_100k_voucher_performance_and_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "scale.lakeside"
            res = perf.benchmark_large_company(p, voucher_count=100000, batch_size=5000)
            self.assertEqual(res["voucher_count"], 100000)
            self.assertEqual(res["final_voucher_count"], 100020)
            self.assertTrue(res["concurrent_writers_ok"], res["concurrent_errors"])
            self.assertLess(res["ledger_lookup_ms"], 1000.0)
            self.assertLess(res["daybook_page_ms"], 500.0)
            opt = perf.optimize_database(p)
            self.assertEqual(opt["journal_mode"].lower(), "wal")
            self.assertIn("idx_journal_day_seq", opt["indexes"])

    def test_schema_v9_rollback_and_safety(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._make_company(td)
            with closing(sqlite3.connect(p)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)
                self.assertEqual(migrations.SCHEMA_VERSION, 9)
            ctl.user(p, "owner1", "Owner", "OwnerStrongPass!1")
            sec.set_granular_permission(
                p, "owner1", "books", can_read=True, can_write=True
            )
            # Blocked when v9-only data exists.
            with self.assertRaisesRegex(ValueError, "v9-only data"):
                migrations.rollback(p, target_version=8, reason="test block")
            # Force rollback succeeds and verifies cleanly.
            migrations.rollback(p, target_version=8, reason="test force", force=True)
            with closing(sqlite3.connect(p)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
            ctl.verify(p)
            # Next write automatically re-upgrades to v9.
            b.post(
                p,
                [
                    {
                        "ref": "reup-1",
                        "date": "2025-04-02",
                        "memo": "Re-upgrade check",
                        "lines": [
                            ("bank", "Dr", "100.00"),
                            ("capital", "Cr", "100.00"),
                        ],
                    }
                ],
            )
            with closing(sqlite3.connect(p)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)
            ctl.verify(p)


if __name__ == "__main__":
    unittest.main()
