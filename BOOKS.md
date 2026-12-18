# Lakeside Books 2.9

Choose **Books → Create company**. Use one file per company, with the earliest posting date as the start. Financial-year shortcuts use April to March. The file is local and unencrypted. Choose **Company → Back up** for an encrypted snapshot. Use a fresh sample company before trying your own records.

## First entries

1. Choose **Manage → Opening balances**. Enter the starting date, unique reference and narration. Add a Bank debit for 50000 and a Capital credit for 50000. Save. Opening entries appear on the first day.
2. Under **Manage**, add a customer ledger under Customers. A subgroup inherits the category of its parent.
3. Choose **New voucher → Sales**. Debit the customer and credit Sales. Use Receipt to debit Bank and credit the customer when paid. For an expense payment debit Rent and credit Bank. Add lines individually and check the difference before saving.
4. Use Contra between cash and bank accounts. Record a credit note as a sales reversal, a debit note as a purchase reversal and Journal for other adjustments. These are accounting entries only. They do not generate stock moves or statutory invoices.
5. Choose Day book, Ledgers, Ledger statement, Cash book, Bank book, Trial balance, Profit & loss or Balance sheet. Cash and bank books combine accounts in the corresponding group. Profit uses the selected period. The balance sheet includes cumulative earnings since inception. The trial balance shows ledger balances through the selected date including year-end closing entries. Select **Manage → Export current report** for CSV.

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

The CLI has no sign-in prompt. Use the desktop for companies with named users. CLI writes to a schema 1 book upgrade it in place. Use a copy.

## Upgrading from 2.6

Close the old app and copy the original file first. Opening an older book in the desktop prompts for a one-way upgrade. Earlier apps cannot read schema 2. No data is sent to Tally. Audit history starts at upgrade, with a count of previous vouchers.

## 2.7 · Match bills and payments

Use separate ledgers under Customers and Suppliers for each party. Choose **Outstanding** to see balances as of To, including earlier entries. Days counts from the voucher date. Customer debits and supplier credits are bills. The other side appears as available credit, including advances and credit notes. Multiple lines for one party in one voucher are netted together. Opening amounts are tracked by voucher reference.

Choose **Manage → Match payments**, pick the party, bill and credit, and confirm the amount and date. Repeat for split receipts or partial payments. This list uses all posted dates, including future entries. Use dates on or after both vouchers and their latest matching activity. Use **Manage → Payment history** to undo one allocation. Neither operation changes the journal. Undo all matches before reversing a voucher.

## 2.8 · Access and period review

**Company → Company access** starts with a local owner. Creating the first named Owner enables sign-in. Owners can reset passwords, disable users, back up and manage periods. Bookkeepers enter vouchers, create ledgers and allocate payments. Viewers can read and export. Close the company to sign out. Switching to Tally Connect leaves the book open. Keep Owner credentials safe. Access rules apply inside Books only. Restrict access to the file and computer separately.

**Company → Audit history** lists changes in UTC. Double-click for details. The journal and history reject routine updates and deletions. Someone with direct database access could still alter them. **Period lock** blocks entries and matches through the selected date. Owners can move a manual lock back with a recorded reason. Final year locks cannot be lifted.

## 2.9 · Backups, recovery and close

Choose **Company → Back up**. Pick a new .lsbak file and a separate password of at least 12 characters. Backups use AES-256-GCM and a password key derived with PBKDF2-HMAC-SHA256. Lakeside checks the SQLite snapshot and reads the encrypted archive back. Keep an off-device copy and store passwords separately. Lost passwords cannot be recovered. Backups need temporary disk space for a private plaintext snapshot and enough memory for the archive.

Test **Restore backup** on the Books start screen. Choose a new private location. The restored working copy is unencrypted and uses the company logins from the backup date. Compare the trial balance and outstanding report before using it. Restoring a pre-close archive also rolls back every subsequent change in that copy.

After March 31 review the reports, then choose **Company → Close year**. The earliest unclosed year comes first. If a manual lock covers the closing date, move it back first. Confirm the result and save a verified pre-close backup. Closing clears income and expense ledgers, transfers net profit or loss to Retained earnings under equity, and permanently locks that year. Balance sheet accounts and open bills continue in the same file. Profit & loss excludes the closing transfer.

These are local INR prototype workflows. Validate on a copy with your accountant. No statutory compliance certification, automatic Tally sync or shared-server access is implied. See the [roadmap](ROADMAP.md).
