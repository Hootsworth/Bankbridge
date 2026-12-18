from datetime import date
from decimal import Decimal as D
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
import xml.etree.ElementTree as ET
import tempfile, unittest
from openpyxl import Workbook
import engine as e, registers as r, routines as a

GST = "27AAPFU0939F1ZV"
ROW = dict(
    Party="A & B",
    Ledger="Sales",
    Invoice="S-1",
    Date="01/04/2025",
    GSTIN=GST,
    Taxable="100",
    CGST="9",
    SGST="9",
    Total="118",
)
TAX = {k: k for k in r.TAX}


def plan(kind="Sales", **kw):
    return r.invoices(
        "Company", [r.parse_row(dict(ROW, **kw), None, kind, False)], TAX, True
    )


class RegisterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_four_types_and_bill(self):
        for k, expected in zip(r.KINDS, ("-118.00", "118.00", "118.00", "-118.00")):
            root = ET.fromstring(r.xml(plan(k)))
            self.assertEqual(root.findtext(".//VOUCHERTYPENAME"), k)
            self.assertEqual(root.findtext(".//PARTYLEDGERNAME"), "A & B")
            self.assertEqual(root.findtext(".//BILLALLOCATIONS.LIST/AMOUNT"), expected)
            self.assertEqual(
                sum(D(n.text) for n in root.findall(".//ALLLEDGERENTRIES.LIST/AMOUNT")),
                0,
            )

    def test_item_register(self):
        book = Workbook()
        sheet = book.active
        sheet["A15"] = "Cover"
        sheet.append(r.FIELDS)
        for i in (1, 2):
            raw = dict(
                ROW, Line=i, Item="Pens", Rate=55, Quantity=2, Discount=10, Unit="Nos"
            )
            sheet.append([raw.get(k) for k in r.FIELDS])
        path = self.dir / "sales.xlsx"
        book.save(path)
        plans = r.invoices("Company", r.read(path, "Sales"), TAX)
        root = ET.fromstring(r.xml(plans))
        self.assertEqual(len(root.findall(".//ALLINVENTORYENTRIES.LIST")), 2)
        self.assertEqual(root.findtext(".//LEDGERENTRIES.LIST/AMOUNT"), "-236.00")
        self.assertEqual(root.findtext(".//BILLEDQTY"), "2 Nos")

    def test_bad_inputs(self):
        for arg in (
            dict(GSTIN=GST[:-1] + "0"),
            dict(Taxable="-100"),
            dict(IGST=10),
            dict(Total=117),
            dict(CGST=8),
            dict(Party=""),
            dict(Item="Tea", Rate=50, Quantity=3, Unit="kg"),
            dict(Date="31/02/2025"),
        ):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                plan(**arg)

    def test_duplicate_sales(self):
        row = r.parse_row(ROW, None, "Sales", False)
        for party in ("A & B", "Other"):
            with self.assertRaises(ValueError):
                r.invoices("Co", [row, dict(row, party=party)], TAX)

    def test_gstr1(self):
        row = r.parse_row(ROW, None, "Sales", True)
        portal = r.json_register(
            {
                "b2b": [
                    {
                        "ctin": GST,
                        "inv": [
                            {
                                "inum": "S-1",
                                "idt": "01-04-2025",
                                "itms": [
                                    {"itm_det": {"txval": 50, "camt": 4.5, "samt": 4.5}}
                                ]
                                * 2,
                            }
                        ],
                    }
                ]
            },
            "Sales",
        )
        self.assertIn("Matched", r.reconcile([row], portal))
        self.assertIn("Repeated", r.reconcile([row, row], portal))
        self.assertIn("Missing in return", r.reconcile([row], []))
        self.assertIn("Missing in books", r.reconcile([], portal))

    def test_2b(self):
        invoice = dict(inum="S-1", dt="01-04-2025", txval=100, igst=18, itcavl="N")
        data = {"data": {"docdata": {"b2b": [dict(ctin=GST, inv=[invoice])]}}}
        report = r.reconcile(
            [r.parse_row(ROW, None, "Purchase", True)],
            r.json_register(data, "Purchase"),
        )
        self.assertIn("ITC flagged", report)
        self.assertIn("IGST", report)
        self.assertNotIn("Matched", report)

    def test_month_end(self):
        rule = a.schedule(
            "Co", "Rent", "31/01/2024", "Monthly", "Rent", "Bank", "100", "Payment"
        )
        plans = a.due([rule], {}, date(2024, 3, 31))
        self.assertEqual(
            [p["date"] for p in plans], ["2024-01-31", "2024-02-29", "2024-03-31"]
        )
        self.assertEqual(
            len(a.due([rule], {plans[0]["id"]: "posted"}, date(2024, 3, 31))), 2
        )
        self.assertEqual(ET.fromstring(r.xml(plans)).findtext(".//AMOUNT"), "-100.00")

    def test_folder(self):
        path = self.dir / "new.csv"
        path.write_text("first")
        (self.dir / "~$file.xlsx").write_text("temp")
        state, files = a.scan(self.dir, {})
        self.assertFalse(files)
        self.assertEqual(a.scan(self.dir, state)[1][0][1], path)
        path.write_text("changed size")
        self.assertFalse(a.scan(self.dir, state)[1])

    def test_rule(self):
        rules = [
            dict(
                ledger="Rent",
                side="out",
                text="office",
                min="100",
                max="150",
                review=True,
            )
        ]
        row = dict(description="office", amount="-100")
        self.assertEqual(e.propose(row, rules, {}, "Bank"), ("Rent", "Review rule"))
        self.assertNotEqual(
            e.propose(dict(row, amount="-151"), rules, {}, "Bank")[1], "Review rule"
        )


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = e.Journal(Path(tmp.name) / "test.sqlite")
        self.writes = []
        self.vouchers = ""
        self.reply = "<RESPONSE><CREATED>1</CREATED></RESPONSE>"
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                root = ET.fromstring(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                if root.findtext("HEADER/TALLYREQUEST") == "Import":
                    test.writes.append(root)
                    response = test.reply
                else:
                    kind = root.findtext(".//COLLECTION/TYPE")
                    content = {
                        "Company": '<COMPANY NAME="Company"/>',
                        "Ledger": '<LEDGER NAME="A &amp; B"/><LEDGER NAME="Sales"/><LEDGER NAME="CGST"/><LEDGER NAME="SGST"/>',
                        "Voucher": test.vouchers,
                    }[kind]
                    response = f"<ENVELOPE><BODY><DATA><COLLECTION>{content}</COLLECTION></DATA></BODY></ENVELOPE>"
                self.send_response(200)
                self.end_headers()
                self.wfile.write(response.encode())

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = server.server_port
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_read_before_write(self):
        r.preflight(self.j, plan(), self.port)
        self.assertFalse(self.writes)
        r.post(self.j, plan(), self.port, Event())
        self.assertEqual(
            self.writes[0].findtext("BODY/DATA/TALLYMESSAGE/VOUCHER/REFERENCE"), "S-1"
        )
        with self.assertRaises(ValueError):
            r.post(self.j, plan(), self.port, Event())
        self.assertEqual(len(self.writes), 1)

    def test_existing_or_unreadable(self):
        for voucher in (
            "<VOUCHER/>",
            "<VOUCHER><REFERENCE>S-1</REFERENCE><VOUCHERTYPENAME>Sales</VOUCHERTYPENAME></VOUCHER>",
        ):
            self.vouchers = voucher
            with self.assertRaises(ValueError):
                r.post(self.j, plan(), self.port, Event())
        self.assertFalse(self.writes)

    def test_ambiguous_response(self):
        self.reply = "<RESPONSE>Unknown Request</RESPONSE>"
        for _ in range(2):
            with self.assertRaises(ValueError):
                r.post(self.j, plan(), self.port, Event())
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.j.history()[plan()[0]["id"]], "pending")

    def test_cancel(self):
        stop = Event()
        stop.set()
        r.post(self.j, plan(), self.port, stop)
        self.assertFalse(self.writes)
