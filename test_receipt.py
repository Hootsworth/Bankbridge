import unittest
from xml.etree.ElementTree import fromstring
from unittest.mock import patch
import tally
import test_bridge


class ReceiptTests(unittest.TestCase):
    def test_spaces(self):
        tally.receipt(
            fromstring(
                "<ENVELOPE><BODY><DATA><CREATED> 1 </CREATED><ERRORS> 0 </ERRORS></DATA></BODY></ENVELOPE>"
            )
        )

    def test_exception(self):
        with self.assertRaisesRegex(tally.ImportIssue, "EXCEPTIONS=1"):
            tally.receipt(
                fromstring(
                    "<RESPONSE><CREATED>0</CREATED><EXCEPTIONS>1</EXCEPTIONS></RESPONSE>"
                )
            )

    def test_missing_count(self):
        with self.assertRaisesRegex(tally.ImportIssue, "DESC not found"):
            tally.receipt(
                fromstring(
                    "<ENVELOPE><HEADER><STATUS>0</STATUS></HEADER><BODY><DATA>DESC not found</DATA></BODY></ENVELOPE>"
                )
            )

    def test_all_errors(self):
        with self.assertRaisesRegex(tally.ImportIssue, "Missing ledger"):
            tally.receipt(
                fromstring(
                    "<RESPONSE><LINEERROR/><LINEERROR>Missing ledger</LINEERROR><CREATED>0</CREATED><ERRORS>1</ERRORS></RESPONSE>"
                )
            )

    def test_no_blind_resend(self):
        t = test_bridge.Tests()
        t.setUp()
        self.addCleanup(t.doCleanups)
        row = t.review()[0]
        entry = dict(row, description="BB-" + row["id"][:12])
        with patch(
            "tally.send", side_effect=tally.ImportIssue("No counts")
        ) as send, patch("tally.bank_entries", return_value=[entry]):
            with self.assertRaisesRegex(ValueError, "was found in Tally"):
                t.post()
        self.assertEqual(send.call_count, 1)
        self.assertEqual(t.j.history()[row["id"]], "posted")
