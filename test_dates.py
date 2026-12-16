from datetime import date, datetime
from unittest import TestCase
from unittest.mock import patch
from xml.etree.ElementTree import fromstring
from openpyxl.utils.datetime import to_excel, WINDOWS_EPOCH, MAC_EPOCH
import statement, tally
from test_bank_read import result, voucher, ENTRY, OTHER, BANK


class Dates(TestCase):
    def test_indian(self):
        for d in [
            "01/04/2025",
            "01-04-25",
            "01.04.2025",
            "1 / 4 / 2025",
            "1 Apr 25",
            "01APR2025",
            "1st April 2025",
            "April 1, 2025",
            "2025/04/01",
            "2025-04-01T01:20:00+05:30",
            "01/04/2025 12:00:00 AM",
            "01042025",
            "20250401",
            20250401.0,
            date(2025, 4, 1),
            datetime(2025, 4, 1, 0, 1),
        ]:
            with self.subTest(d=d):
                self.assertEqual(statement.day(d), "2025-04-01")
        self.assertEqual(statement.display_date("2025-04-01"), "01 Apr 2025")

    def test_excel(self):
        for epoch in [WINDOWS_EPOCH, MAC_EPOCH]:
            x = to_excel(datetime(2025, 4, 1, 13, 15), epoch)
            self.assertEqual(statement.day(x, epoch), "2025-04-01")
            self.assertEqual(statement.day(str(x), epoch), "2025-04-01")

    def test_invalid(self):
        for x in [
            "31/04/2025",
            "29/02/2025",
            "04/25/2025",
            "0",
            "01/04/2025 27:04:25",
            "01/04/2025 other",
        ]:
            with self.assertRaises(ValueError):
                statement.day(x)
        self.assertEqual(statement.day("04/25/2025", month_first=True), "2025-04-25")

    def test_end_to_end(self):
        row = statement.parse(
            b"Date,Narration,Payment,Receipt,Ledger,Voucher,Status\n01/04/2025,A,,25,Customer,Receipt,Ready"
        )["rows"][0]
        row.update(id="abc", ledger=row["supplied"])
        xml = fromstring(tally.vouchers("Demo", BANK, [row]))
        self.assertEqual(xml.findtext(".//DATE"), "20250401")
        self.assertEqual(xml.findtext(".//EFFECTIVEDATE"), "20250401")
        for d in ["01/04/2025", "1-Apr-25", "20250401", "2025-04-01"]:
            with patch(
                "tally.request", return_value=result(voucher(ENTRY + OTHER, d))
            ) as fetch:
                book = tally.bank_entries("Demo", BANK, row["date"], row["date"], 9000)
                self.assertEqual(book[0]["date"], row["date"])
                self.assertEqual(
                    fromstring(fetch.call_args.args[0]).findtext(".//SVFROMDATE"),
                    "01-Apr-2025",
                )
