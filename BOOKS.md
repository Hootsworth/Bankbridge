# Lakeside Books 2.6

Choose **Books → Create company**. Use one file per company, with the earliest posting date as the start. Financial-year shortcuts use April to March. The file is local and unencrypted. Close Lakeside before making a backup. Use a fresh sample company before trying your own records.

## First entries

1. Choose **Manage → Opening balances**. Enter the starting date, unique reference and narration. Add a Bank debit for 50000 and a Capital credit for 50000. Save. Opening entries appear on the first day.
2. Under **Manage**, add a customer ledger under Customers. A subgroup inherits the category of its parent.
3. Choose **New voucher → Sales**. Debit the customer and credit Sales. Use Receipt to debit Bank and credit the customer when paid. For an expense payment debit Rent and credit Bank. Add lines individually and check the difference before saving.
4. Use Contra between cash and bank accounts. Record a credit note as a sales reversal, a debit note as a purchase reversal and Journal for other adjustments. These are accounting entries only. They do not generate stock moves or statutory invoices.
5. Choose Day book, Ledgers, Ledger statement, Cash book, Bank book, Trial balance, Profit & loss or Balance sheet. Cash and bank books combine accounts in the corresponding group. Profit uses the selected period. The balance sheet includes cumulative earnings since inception. The trial balance shows ledger balances through the selected date without year-end closing entries. Select **Manage → Export current report** for CSV.

## Local voucher import

Choose **Manage → Import vouchers** and download a blank CSV. Use these exact columns with one line per ledger. Keep references unique for the whole company. Repeat date, type, narration and reference across the lines of a voucher.

```csv
Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount
01/04/2026,Payment,P-001,Office rent,Rent,Dr,3000
01/04/2026,Payment,P-001,Office rent,Bank,Cr,3000
```

Review before saving. Conflicting references or a failed line stop the batch. Exact replays leave the original unchanged. Correct an error with a separate balanced journal. Keep evidence of the original reference. Tally Connect has separate formats for statements, invoices and GST files.

## Command-line example for source installations

The underlying journal runs on Python 3.11 or 3.12 using the standard library. Use fictional data in a fresh file. The command-line example creates its own chart of accounts.

Run these commands from the repository root. If demo.sqlite already exists, choose a fresh path throughout.

```sh
python3 books.py demo.sqlite create "Studio" 2026-04-01
python3 books.py demo.sqlite account Bank asset
python3 books.py demo.sqlite account Capital equity
python3 books.py demo.sqlite account Receivables asset
python3 books.py demo.sqlite account Services income
python3 books.py demo.sqlite account Rent expense
python3 books.py demo.sqlite post examples/month.json
python3 books.py demo.sqlite report 2026-04-30
```

On Windows use `py -3` in place of `python3`. The sample records ₹50,000 of capital, a ₹12,000 service invoice, an ₹8,000 receipt and ₹3,000 rent. It ignores tax and uses simplified accounts. Check these amounts against your output.

| Result | INR |
|---|---:|
| Bank | 55,000 |
| Receivables | 4,000 |
| Total assets | 59,000 |
| Liabilities | 0 |
| Capital plus profit | 59,000 |
| Profit since the start of the book | 9,000 |
| Trial balance on each side | 62,000 |

Post the same file again. The journal still contains four entries. Now lock April and reverse the rent in May.

```sh
python3 books.py demo.sqlite post examples/month.json
python3 books.py demo.sqlite lock 2026-04-30
python3 books.py demo.sqlite reverse PAY-1 REV-1 2026-05-01 "Reverse sample rent"
python3 books.py demo.sqlite report 2026-05-01
```

The May report shows cumulative profit of ₹12,000. The April report stays unchanged. Locks only advance in this preview.

[Example input](examples/month.json) uses unique references per company, ISO dates, a memo and lines of account, Dr or Cr and a positive INR string. Each batch commits as one transaction. Debits must equal credits. A repeated reference with different content stops the batch. Account names and references ignore case and repeated spaces.

This is an unencrypted, single-company, single-currency prototype. It has no user authentication, secure audit trail, backup manager, fiscal closing entries, tax logic, invoice allocation or upgrade guarantee. The report is cumulative and loads the journal into memory. SQLite triggers discourage accidental edits but do not protect against someone with file access. Run `python3 -m unittest test_books` for the core tests. See the [roadmap](ROADMAP.md) before extending the database.
