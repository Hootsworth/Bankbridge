import unittest, tempfile, io, threading
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import engine as e, statement, tally

sample = Path("static/sample.xlsx").read_bytes()
company = "Demo & Co"
bank = "HDFC"
ledgers = {
    bank: "Bank Accounts",
    "Cash": "Cash-in-Hand",
    "Lotus": "Sundry Debtors",
    "Paper & Ink": "Sundry Creditors",
    "Fees": "Indirect Expenses",
}
rules = [
    dict(text=t, side=s, ledger=l)
    for t, s, l in [
        ("lotus", "in", "Lotus"),
        ("paper", "out", "Paper & Ink"),
        ("charges", "out", "Fees"),
    ]
]


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.j = e.Journal(Path(temp.name) / "bridge.sqlite")
        self.data = statement.parse(sample)
        self.stop = threading.Event()
        self.sent = []
        self.books = []
        for name, fn in [
            ("snapshot", lambda *args: (ledgers, self.books)),
            ("tally.send", lambda data, port: self.sent.append(ET.fromstring(data))),
        ]:
            mock = patch("engine." + name, side_effect=fn)
            mock.start()
            self.addCleanup(mock.stop)

    def review(self):
        return e.review(self.data, company, bank, ledgers, rules, self.j, self.books)[0]

    def post(self, rows=None, progress=lambda *_: None):
        return e.post(
            self.j,
            self.data,
            company,
            bank,
            9000,
            rows or self.review(),
            self.stop,
            progress,
        )

    def test_duplicate_protection(self):
        self.post()
        with self.assertRaises(ValueError):
            self.post()
        self.assertEqual(len(self.sent), 3)
        for xml, kind, value in zip(
            self.sent,
            ["Receipt", "Payment", "Payment"],
            ["-22500.00", "1250.00", "35.40"],
        ):
            self.assertEqual(xml.findtext(".//SVCURRENTCOMPANY"), company)
            self.assertEqual(xml.findtext("HEADER/TALLYREQUEST"), "Import")
            self.assertEqual(xml.findtext("HEADER/TYPE"), "Data")
            self.assertEqual(xml.findtext("HEADER/ID"), "Vouchers")
            self.assertTrue(xml.findtext("BODY/DESC/STATICVARIABLES/SVCURRENTCOMPANY"))
            self.assertIsNotNone(xml.find("BODY/DATA/TALLYMESSAGE/VOUCHER"))
            self.assertEqual(xml.findtext(".//VOUCHERTYPENAME"), kind)
            self.assertEqual(xml.findtext(".//AMOUNT"), value)
            self.assertEqual(sum(float(n.text) for n in xml.iter("AMOUNT")), 0)

    def test_cancel_and_resume(self):
        self.post(progress=lambda *_: self.stop.set())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.j.events()[0][5], "Cancelled")
        self.stop.clear()
        self.post()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(
            len(set(v.find(".//VOUCHER").get("REMOTEID") for v in self.sent)), 3
        )

    def test_legacy_pending(self):
        r = self.review()[0]
        with self.j.open() as db:
            db.execute(
                "INSERT INTO history(id,status) VALUES (?,'pending')", (r["id"],)
            )
        self.j = e.Journal(self.j.path)
        self.post()
        self.assertEqual(len(self.sent), 2)
        e.resolve(self.j, company, bank, self.review()[0], False)
        self.post()
        self.assertEqual(len(self.sent), 3)

    def test_response_lost(self):
        mock = patch("tally.bank_entries", return_value=[])
        mock.start()
        self.addCleanup(mock.stop)
        with patch("tally.send", side_effect=TimeoutError()):
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                self.post()
        r = self.review()[0]
        self.books = [dict(r, description="BB-" + r["id"][:12])]
        pending = self.review()[0]
        self.assertEqual(pending["status"], "Pending")
        with self.assertRaises(ValueError):
            e.resolve(self.j, company, bank, pending, False)
        e.resolve(self.j, company, bank, pending, True)
        self.post()
        self.assertEqual(len(self.sent), 2)

    def test_changed_books(self):
        before = self.review()
        self.books.append(before[0])
        with self.assertRaises(ValueError):
            self.post(before)
        self.assertFalse(self.sent)

    def test_possible(self):
        self.books.append(dict(self.review()[0], description="Unknown", reference=""))
        self.assertEqual(self.review()[0]["status"], "Possible match")
        self.post()
        self.assertEqual(len(self.sent), 2)

    def test_conflicts(self):
        r = self.data["rows"][0]
        self.assertEqual(
            e.propose(
                r,
                rules + [dict(text="stores", side="in", ledger="Conflict")],
                ledgers,
                bank,
            )[1],
            "Rule conflict",
        )

    def test_alternate_names(self):
        row = dict(description="NEFT / Lotus Stores", amount="1.23")
        self.assertEqual(
            e.propose(row, [], {"Lotus Stores Pvt Ltd": ""}, bank),
            ("Lotus Stores Pvt Ltd", "Similar name"),
        )

    def test_ledger_column(self):
        data = statement.parse(
            b"Date,Description,Debit,Credit,Counter Ledger\n1/5/25,Test,21,,New Vendor"
        )
        rows, _ = e.review(data, company, bank, ledgers, [], self.j, [])
        self.assertEqual(
            (rows[0]["status"], rows[0]["group"]), ("New ledger", "Sundry Creditors")
        )
        self.assertFalse(self.sent)

    def test_ledger_approval(self):
        def collection(k, *args, **kwargs):
            return {
                "Company": {company: ""},
                "Group": {"Sundry Creditors": ""},
                "Ledger": {**ledgers, **{
                    msg.findtext(".//LEDGER/NAME"): msg.findtext(".//LEDGER/PARENT")
                    for msg in self.sent
                }},
            }[k]

        with patch("tally.collection", side_effect=collection):
            e.create_approved(
                self.j,
                company,
                bank,
                9000,
                {"Widgets & Co": "Sundry Creditors"},
                self.stop,
            )
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0].findtext("HEADER/ID"), "All Masters")
        self.assertEqual(self.sent[0].findtext(".//LEDGER/PARENT"), "Sundry Creditors")
        self.assertEqual(self.sent[0].findtext(".//LEDGER/NAME"), "Widgets & Co")

    def test_contra(self):
        r = dict(self.review()[1], ledger="Cash")
        r["kind"] = e.kind(r, ledgers)
        self.assertEqual(
            ET.fromstring(tally.vouchers(company, bank, [r])).findtext(
                ".//VOUCHERTYPENAME"
            ),
            "Contra",
        )

    def test_tally_read(self):
        xml = ET.fromstring(
            "<ENVELOPE><BODY><DATA><COLLECTION><VOUCHER><DATE>20251201</DATE><ALLLEDGERENTRIES.LIST><LEDGERNAME>HDFC</LEDGERNAME><AMOUNT>-25</AMOUNT></ALLLEDGERENTRIES.LIST><ALLLEDGERENTRIES.LIST><LEDGERNAME>Lotus</LEDGERNAME><AMOUNT>25</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></COLLECTION></DATA></BODY></ENVELOPE>"
        )
        with patch("tally.request", return_value=xml):
            r = tally.bank_entries(company, bank, "2025-12-01", "2025-12-02", 9000)[0]
        self.assertEqual((r["amount"], r["ledger"]), ("25.00", "Lotus"))

    def test_malformed(self):
        with patch("tally.request", return_value=ET.fromstring("<RESPONSE/>")):
            with self.assertRaises(ValueError):
                tally.bank_entries(company, bank, "2025-12-01", "2025-12-02", 9000)

    def test_settings(self):
        self.j.profile(
            self.data, dict(company=company, bank=bank, rules=rules, auto=True)
        )
        self.assertEqual(self.j.profile(self.data)["rules"], rules)
        with self.assertRaises(ValueError):
            self.j.profile(dict(self.data, holder="Unknown"))

    def test_auto_detect(self):
        with patch("tally.collection", return_value={company: ""}) as call:
            self.assertEqual(tally.detect("9017"), (9017, [company]))
            call.assert_called_once_with("Company", port=9017, timeout=3)

    def test_csv(self):
        rows = statement.parse(
            b'Date,Particulars,Amount,Dr/Cr\n15-Apr-25,ABC,"1,23,456.78",Dr\n16/04/2025,XYZ,7,Cr\ninvalid,Y,5,Cr'
        )
        self.assertEqual([r["amount"] for r in rows["rows"]], ["-123456.78", "7.00"])
        self.assertEqual(len(rows["issues"]), 1)

    def test_custom(self):
        rows = statement.parse(
            b"X,Y,Z\n01.05.2025,test,300",
            dict(header="1", date="A", description="B", amount="C", signed=True),
        )
        self.assertEqual(rows["rows"][0]["amount"], "300.00")

    def test_balance(self):
        data = b"Date,Narration,Debit,Credit,Balance\n02/05/2025,X,20,,80\n01/05/2025,Y,,100,100"
        self.assertFalse(statement.parse(data)["issues"])
        self.assertTrue(statement.parse(data.replace(b"80", b"79"))["issues"])

    def test_xls(self):
        import xlwt

        x = xlwt.Workbook()
        s = x.add_sheet("SBI")
        for i, row in enumerate(
            [
                ["Txn Date", "Description", "Debit", "Credit"],
                ["02/01/2025", "Test", 11.4, ""],
            ]
        ):
            for j, v in enumerate(row):
                s.write(i, j, v)
        b = io.BytesIO()
        x.save(b)
        self.assertEqual(statement.parse(b.getvalue())["rows"][0]["amount"], "-11.40")


if __name__ == "__main__":
    unittest.main()
