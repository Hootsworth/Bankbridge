import csv
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
from xml.etree import ElementTree

from openpyxl import Workbook

import books as b
import commerce
import controls
import engine
import employees
import governance
import import_centre as ic
import import_watch as watch
import inventory
import local_books as lb
import registers
import supply
import tally
import tally_masters as masters
import tax_returns

DAY = "2026-04-01"
GSTIN = "27AAPFU0939F1ZV"
EXPENSE = "Date,Reference,Expense,PaidFrom,Amount\n2026-04-01,Ex1,Rent,Bank,100"
BANK = "Date,Narration,Debit,Credit,Reference,Ledger\n"


class CentreTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.dir = Path(td.name)
        self.path = self.dir / "books.lakeside"
        lb.setup(self.path, "Studio", DAY)
        self.addCleanup(controls.logout, self.path)
        patcher = patch.object(engine, "HOME", self.dir / "profile")
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, data, name="test.csv", **options):
        f = self.dir / name
        f.write_text(data, encoding="utf8")
        return f, options

    def run_batch(self, *jobs):
        token, results = ic.process(self.path, jobs)
        self.assertEqual(ic.process(self.path, jobs, approval=token)[1], results)
        return results

    def sql(self, statement):
        with b.transaction(self.path) as db:
            return db.execute(statement).fetchall()

    def test_rollback_and_stale_approval(self):
        job = self.file(EXPENSE)
        token, _ = ic.process(self.path, [job])
        self.assertFalse(self.sql("select * from journal"))
        job[0].write_text(EXPENSE + "0")
        with self.assertRaisesRegex(ValueError, "changed"):
            ic.process(self.path, [job], approval=token)
        self.assertFalse(self.sql("select * from journal"))
        token, _ = ic.process(self.path, [job])
        lb.add(self.path, "Other", "Customers")
        with self.assertRaisesRegex(ValueError, "changed"):
            ic.process(self.path, [job], approval=token)
        self.assertFalse(self.sql("select * from journal"))

    def test_atomic_failure_and_lock(self):
        first = self.file(EXPENSE)
        other = self.file(
            EXPENSE.replace("Rent", "Missing").replace("Ex1", "Ex2"), "two.csv"
        )
        with self.assertRaisesRegex(ValueError, "two.csv"):
            ic.process(self.path, [first, other], approval="bad")
        self.assertFalse(self.sql("select * from journal"))
        b.lock(self.path, DAY)
        with self.assertRaisesRegex(ValueError, "locked"):
            ic.process(self.path, [first])

    def test_csv_and_excel_templates(self):
        book = Workbook()
        book.active.append(["Report"])
        book.active.append(["Spend", "ID", "PaidFrom", "Date", "INR"])
        book.active.append(["Rent", "e1", "Bank", datetime(2026, 4, 2), 425])
        f = self.dir / "test.xlsx"
        book.save(f)
        options = dict(
            kind="Expenses",
            mapping={"Expense": "Spend", "Reference": "ID", "Amount": "INR"},
        )
        self.run_batch((f, options))
        self.assertEqual(
            self.sql("SELECT ref,day FROM journal"), [("e1", "2026-04-02")]
        )
        book.active["E3"] = "=1+1"
        book.save(f)
        with self.assertRaisesRegex(ValueError, "formula"):
            ic.parse(f, options)

    def test_party_and_all_register_kinds(self):
        parties = self.file(
            f"Name,Group,Contact,Address,Days,GSTIN\nCustomer,Customers,Dev,Pune,30,{GSTIN}\nVendor,Suppliers,Jo,Goa,15,",
            "parties.csv",
        )
        sales = self.file(
            "Date,Party,Invoice,Ledger,Taxable\n2026-04-01,Customer,S1,Sales,120",
            kind="Sales",
        )
        more = self.file(
            "Type,Date,Invoice,Party,Ledger,Taxable\nPurchase,2026-04-01,P1,Vendor,Purchases,500\nDebit Note,2026-04-01,D1,Vendor,Purchases,50\nCredit Note,2026-04-01,C1,Customer,Sales,30",
            "more.csv",
        )
        self.run_batch(sales, more, parties)
        self.assertEqual(
            {x[0] for x in self.sql("select kind from voucher_kind")},
            set(registers.KINDS),
        )
        self.assertEqual(self.sql("select gstin from party_addresses"), [(GSTIN,)])
        self.assertIn("skipped", self.run_batch(sales)[0][2])
        self.assertEqual(len(self.sql("select * from journal")), 4)
        with self.assertRaisesRegex(ValueError, "Choose Sales"):
            ic.parse(sales[0], {})

    def test_ledger_updates(self):
        self.run_batch(
            self.file(
                "Name,Group,Alias,RenameTo\nRent,Operating expenses,Lease,Office rent"
            )
        )
        self.assertIn("Office rent", lb.chart(self.path)[4])
        self.run_batch(self.file("Name,Contact,Days\nCo,Ada,14", kind="Customers"))
        self.run_batch(self.file("Name,Days\nCo,20", kind="Customers"))
        self.assertEqual(self.sql("SELECT contact,terms FROM profiles"), [("Ada", 20)])

    def test_openings_vouchers(self):
        self.run_batch(
            self.file(
                "Reference,Ledger,Dr/Cr,Amount\nOB,Bank,Dr,500\nOB,Capital,Cr,500"
            ),
            self.file(
                "Reference,Party,Offset,Dr/Cr,Amount\nOld-1,Receivables,Capital,Dr,100",
                "bills.csv",
            ),
            self.file(
                "Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount\n2026-04-02,Receipt,R1,Paid,Bank,Dr,100\n2026-04-02,Receipt,R1,Paid,Receivables,Cr,100",
                "v.csv",
            ),
        )
        self.assertEqual(len(self.sql("select * from journal")), 3)
        self.assertTrue(governance.verify_audit_chain(self.path))

    def test_inventory(self):
        self.run_batch(
            self.file("SKU,Name,Unit\nX,Pen,Nos", "items.csv"),
            self.file("SKU,Date,Listing,Rate\nX,2026-04-01,Retail,40", "prices.csv"),
            self.file(
                "Reference,SKU,Batch,Quantity,Warehouse,Bin,Value,Capital\nop,X,one,4,Main,A,100,Capital"
            ),
        )
        with b.transaction(self.path) as db:
            self.assertEqual(inventory.quote(db, "x", "Retail", DAY, 2), 8000)
            self.assertEqual(inventory.Stock(db).rows[0]["qty"], 4)
        self.assertEqual(self.sql("select kind from voucher_kind"), [("Opening",)])

    def test_payroll(self):
        self.run_batch(
            self.file(
                "Employee,Date,Status,Overtime\nE1,2026-04-01,Present,2", "days.csv"
            ),
            self.file("Employee,Name,JoinDate\nE1,Alex,2026-04-01"),
            self.file(
                "Employee,EffectiveFrom,Basic,OvertimeRate\nE1,2026-04-01,20000,150",
                "pay.csv",
            ),
        )
        self.assertEqual(len(employees.list_attendance(self.path)), 1)
        self.assertEqual(len(employees.salary_history(self.path, "E1")), 1)

    def test_gst_snapshots(self):
        supply.registration(self.path, GSTIN, DAY, "Regular")
        job = self.file(tax_returns.HEADER + "\n" + tax_returns.EXAMPLE)
        self.assertIn("Add", self.run_batch(job)[0][2])
        job[0].write_text(
            tax_returns.HEADER + "\n" + tax_returns.EXAMPLE.replace("1000", "1100")
        )
        self.assertIn("Replace", self.run_batch(job)[0][2])

    def test_assets_settlements(self):
        lb.add(self.path, "Gateway", "Other assets")
        self.run_batch(
            self.file(
                commerce.PAYOUT_HEADER
                + "\nStripe,p1,2026-04-01,Bank,Gateway,200,10,0,0,0,0,190"
            ),
            self.file(
                "Reference,Date,Name,Bank,Cost,LifeMonths\na1,2026-04-01,Machine,Bank,1000,60",
                "asset.csv",
            ),
        )
        self.assertEqual(len(self.sql("select * from journal")), 2)

    def test_bank_match_overlap_and_distinct_banks(self):
        self.run_batch(self.file(EXPENSE))
        first = "2026-04-02,Rent,100,,Ex1,Rent"
        second = "2026-04-02,Rent,25,,Ex2,Rent"
        res = self.run_batch(self.file(BANK + first, bank="Bank"))
        self.assertIn("1 matched", res[0][2])
        self.assertIn(
            "1 already cleared",
            self.run_batch(self.file(BANK + first + "\n" + second, bank="Bank"))[0][2],
        )
        lb.add(self.path, "Other", "Bank accounts")
        self.run_batch(
            self.file(BANK + first.replace("Rent,100", "Other rent,100"), bank="Other")
        )
        self.assertEqual(len(self.sql("select * from cleared")), 3)
        with self.assertRaisesRegex(ValueError, "Repeated movement"):
            ic.process(self.path, [self.file(BANK + first + "\n" + first, bank="Bank")])

    def test_bank_mapping_and_missing_counter(self):
        job = self.file(
            "When,Desc,Paid,Got\n2026-04-02,Rent,50,",
            kind="Bank",
            bank="Bank",
            mapping=dict(Date="When", Narration="Desc", Debit="Paid", Credit="Got"),
        )
        with self.assertRaisesRegex(ValueError, "counter ledger"):
            ic.process(self.path, [job])
        job[1]["lines"] = {"0": {"counter": "Rent"}}
        self.run_batch(job)

    def test_access(self):
        controls.user(self.path, "owner", "Owner", "GoodPassword123!")
        controls.user(self.path, "read", "Viewer", "GoodPassword123!")
        controls.login(self.path, "read", "GoodPassword123!")
        with self.assertRaises(PermissionError):
            ic.process(self.path, [self.file(EXPENSE)])
        with self.assertRaises(PermissionError):
            watch.scan(self.path)

    def test_watch(self):
        now = datetime.now().replace(microsecond=0)
        folder = self.dir / "input"
        folder.mkdir()
        f, _ = self.file(EXPENSE, "input/rent.csv")
        spec = dict(
            kind="Expenses", folder=str(folder), first=now.isoformat(), cadence="Weekly"
        )
        watch.save(self.path, "Rent", spec)
        self.assertEqual(watch.scan(self.path, now), 0)
        self.assertEqual(watch.scan(self.path, now + timedelta(days=15)), 1)
        self.assertEqual(watch.scan(self.path, now + timedelta(days=15), True), 0)
        self.assertEqual(len(watch.history(self.path, "Pending")), 1)
        self.assertFalse(self.sql("select * from journal"))
        watch.save(self.path, "Rent", dict(spec, auto=True))
        f.write_text(EXPENSE.replace("Ex1", "Ex2"))
        self.assertEqual(watch.scan(self.path, now + timedelta(days=20)), 1)
        self.assertEqual(len(watch.history(self.path, "Processed")), 1)
        self.assertEqual(len(self.sql("select * from journal")), 1)
        f.write_text("wrong format")
        self.assertEqual(watch.scan(self.path, now + timedelta(days=25)), 1)
        self.assertEqual(len(watch.history(self.path, "Failed")), 1)
        watch.remove(self.path, "Rent")
        self.assertFalse(watch.templates(self.path))

    def test_statement_cannot_cross_banks(self):
        job = self.file(BANK + "2026-04-02,Rent,100,,cash,Rent", bank="Bank")
        self.run_batch(job)
        lb.add(self.path, "Other", "Bank accounts")
        with self.assertRaisesRegex(ValueError, "different bank"):
            self.run_batch((job[0], {"bank": "Other"}))

    def test_trial_balance_and_template_conflict(self):
        self.run_batch(self.file("Ledger,Debit,Credit\nBank,20,\nCapital,,20"))
        self.assertEqual(self.sql("select kind from voucher_kind"), [("Opening",)])
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.run_batch(
                self.file(
                    "Type,Date,Invoice,Party,Ledger,Taxable\nPurchase,2026-04-01,A,Payables,Purchases,12",
                    kind="Sales",
                )
            )

    def test_automatic_cannot_post_openings(self):
        job = self.file(
            "Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount\n2026-04-01,Opening,ob,Initial,Bank,Dr,1",
            kind="Vouchers",
        )
        with self.assertRaisesRegex(ValueError, "manual review"):
            ic.process(self.path, [job], automatic=True)

    def test_missing_bank_exception_only_for_new_names(self):
        with patch.object(
            tally,
            "collection",
            side_effect=[{"Co": ""}, {"Existing": "Sales Accounts"}],
        ):
            with self.assertRaises(engine.MissingBank):
                engine.snapshot("Co", "HDFC", {}, 9000)
        with patch.object(
            tally,
            "collection",
            side_effect=[{"Co": ""}, {"Existing": "Sales Accounts"}],
        ):
            with self.assertRaisesRegex(ValueError, "existing bank"):
                engine.snapshot("Co", "Existing", {}, 9000)

    def test_schedule_dates(self):
        jan = datetime(2028, 1, 31, 9)
        spec = dict(first=jan.isoformat(), cadence="Monthly")
        feb = watch.advance(spec, jan)
        self.assertEqual(feb.day, 29)
        self.assertEqual(watch.advance(spec, feb).day, 31)
        self.assertEqual(
            watch.advance(dict(cadence="Custom days", days=10), jan) - jan,
            timedelta(days=10),
        )
        with self.assertRaises(ValueError):
            watch.save(
                self.path, "Unsafe", dict(kind="Auto", folder=str(self.dir), auto=True)
            )


class MasterTests(unittest.TestCase):
    def test_review_and_create(self):
        ledgers = {"ABC Private Limited": "Sundry Debtors"}
        groups = {"Sales Accounts": "", "Duties & Taxes": "", "Sundry Debtors": ""}

        def lookup(kind, *args, **kwargs):
            return {"Ledger": ledgers, "Company": {"Co": ""}, "Group": groups}[kind]

        def send(data, port):
            root = ElementTree.fromstring(data)
            ledger = root.find(".//LEDGER")
            ledgers[ledger.findtext("NAME")] = ledger.findtext("PARENT")

        plans = registers.invoices(
            "Co",
            [
                registers.parse_row(
                    dict(
                        Date=DAY,
                        Invoice=str(i),
                        Party=name,
                        Ledger="Sales",
                        Taxable="100",
                        IGST="5",
                        GSTIN=GSTIN,
                        Address="Pune",
                        State="Maharashtra",
                    ),
                    None,
                    "Sales",
                    False,
                )
                for i, name in enumerate(("ABC Pvt Ltd", "New party"))
            ],
            {"IGST": "Tax"},
            True,
        )
        with patch.object(tally, "collection", side_effect=lookup), patch.object(
            tally, "send", side_effect=send
        ) as sender:
            proposals, _, _ = masters.inspect("Co", plans, 9000)
            self.assertEqual(proposals["ABC Pvt Ltd"]["match"], "ABC Private Limited")
            proposals["ABC Pvt Ltd"]["use"] = "ABC Private Limited"
            result = masters.resolve(
                Mock(), "Co", plans, 9000, threading.Event(), proposals
            )
            self.assertEqual(result[0]["party"], "ABC Private Limited")
            self.assertEqual(ledgers["Tax"], "Duties & Taxes")
            self.assertEqual(sender.call_count, 3)
            xml = b"".join(call.args[0] for call in sender.call_args_list)
            self.assertIn(b"<ISBILLWISEON>Yes", xml)
            self.assertIn(b"<ADDRESS>Pune", xml)
            self.assertIn(GSTIN.encode(), xml)

    def test_no_confirmation_from_tally(self):
        with patch.object(
            tally,
            "collection",
            side_effect=[
                {"Co": ""},
                {"Sales Accounts": ""},
                {"Other": ""},
                {"Other": ""},
            ],
        ), patch.object(tally, "create_ledger"):
            with self.assertRaisesRegex(ValueError, "Verify"):
                engine.create_approved(
                    Mock(),
                    "Co",
                    "Registers",
                    9000,
                    {"Sales": "Sales Accounts"},
                    threading.Event(),
                )
