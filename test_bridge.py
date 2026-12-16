import unittest, tempfile, io, json, os
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import app, statement, tally

sample = Path("static/sample.xlsx").read_bytes()
cfg = dict(
    company="Demo & Co",
    bank="HDFC",
    auto=True,
    rules=[
        dict(text=t, side=s, ledger=l)
        for t, s, l in [
            ("lotus", "in", "Lotus"),
            ("paper", "out", "Paper & Ink"),
            ("charges", "out", "Fees"),
        ]
    ],
)


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        app.DB = Path(self.temp.name) / "test.sqlite"
        self.client = app.app.test_client()
        self.sent = []
        self.reject = False
        test = self

        class FakeHTTP:
            def __init__(self, *a, **kw):
                pass

            def request(self, method, path, data, headers):
                xml = ET.fromstring(data)
                if xml.findtext(".//COLLECTION/TYPE") == "Company":
                    self.data = '<COMPANY NAME="Demo &amp; Co"/>'
                elif xml.findtext(".//COLLECTION/TYPE") == "Ledger":
                    self.data = '<LEDGER NAME="HDFC"><PARENT>Bank Accounts</PARENT></LEDGER><LEDGER NAME="Fees"/><LEDGER NAME="Lotus"/><LEDGER NAME="Paper &amp; Ink"/>'
                else:
                    test.sent.append(xml)
                    self.data = (
                        "<LINEERROR>Rejected</LINEERROR>"
                        if test.reject
                        else "<CREATED>1</CREATED><ERRORS>0</ERRORS>"
                    )

            def getresponse(self):
                return self

            status = 200

            def read(self, n):
                return ("<RESPONSE>" + self.data + "</RESPONSE>").encode()

            def close(self):
                pass

        mock = patch.object(tally, "HTTPConnection", FakeHTTP)
        mock.start()
        self.addCleanup(mock.stop)

    def call(self, path, data=sample, config=cfg):
        return self.client.post(
            "/api/" + path,
            base_url=f"http://127.0.0.1:{app.PORT}",
            headers={"X-Bridge": app.TOKEN},
            data=dict(
                file=(io.BytesIO(data), "test.xlsx"),
                config=json.dumps(config),
                choices=json.dumps(["Lotus", "Paper & Ink", "Fees"]),
            ),
        )

    def test_auto(self):
        self.assertEqual(self.call("auto").status_code, 400)
        self.assertEqual(self.call("save").status_code, 200)
        response = self.call("auto")
        self.assertEqual(response.json, {"posted": 3})
        self.assertEqual(self.call("auto").status_code, 400)
        self.assertEqual(len(self.sent), 3)
        for xml, kind, bank in zip(
            self.sent,
            ["Receipt", "Payment", "Payment"],
            ["-22500.00", "1250.00", "35.40"],
        ):
            self.assertEqual(xml.findtext(".//SVCURRENTCOMPANY"), "Demo & Co")
            self.assertEqual(xml.findtext(".//VOUCHERTYPENAME"), kind)
            self.assertEqual(xml.findtext(".//AMOUNT"), bank)
            self.assertEqual(sum(float(n.text) for n in xml.iter("AMOUNT")), 0)

    def test_error(self):
        self.reject = True
        self.assertIn("Rejected", self.call("post").json["error"])
        self.assertEqual(self.call("post").status_code, 400)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.call("preview").json["rows"][0]["status"], "pending")

    def test_unmatched(self):
        self.call("save", config=dict(cfg, rules=cfg["rules"][:1]))
        self.assertEqual(self.call("auto").status_code, 400)
        self.assertFalse(self.sent)

    def test_export(self):
        self.assertEqual(
            len(ET.fromstring(self.call("export").data).findall(".//VOUCHER")), 3
        )
        self.assertFalse(self.sent)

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
