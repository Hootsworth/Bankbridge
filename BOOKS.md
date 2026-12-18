# Lakeside Books 3.9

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


## Trade & banking · 3.0–3.6

Use **Books → Trade & banking**. Back up the closed company before upgrading. A Bookkeeper or Owner should open a 2.9 book once to create the extra tables. Keep using the new app for that file. Older versions cannot enforce the new rules.

1. **Party directory** uses a separate Customers or Suppliers ledger per party. Record contact details, billing and shipping addresses, credit days, a net exposure limit and annual interest. Zero disables the limit. Terms are captured when posting, so changes do not rewrite old due dates. Use distinct opening references. Record advances as receipts or payments.
2. **Invoice or return** records an accounting voucher. Choose a Credit Note for a sales return or a Debit Note for a purchase return. Net equals gross less discount plus fee and signed round-off. These adjustments share the selected income or expense ledger. Match the return to the original under Manage. These are not statutory tax invoices.
3. **Ageing & reminders** uses the report end date. Older entries without terms are due immediately. Interest is an estimate on remaining principal for overdue days using a 365-day year. It does not reconstruct historical daily balances. Select a row to draft a party statement. Save locally and review before sharing.
4. **Import bank statement** accepts the statement layouts supported by the local parser. Review the account and each movement. Match an existing entry or choose a counter ledger, with optional charges included in the bank movement. For transfers, first post against the other bank, then match that same voucher from the second statement. Use a distinct ID only after independently confirming two identical movements. Each confirmation commits separately. Review unresolved movements in the reopened file. **Bank reconciliation** compares the entered closing balance with cleared entries through the selected date. Use manual clearance for verified opening balances. An Owner can unmatch an open-period clearance without reversing the voucher.
5. **Cheques & advice** tracks received and issued cheques by bank and number. Register first, deposit on or after the due date, then match. A bounce reverses the voucher and restores matched bills. Export advice or a register as generic CSV. Check the required format independently before using a bank portal.
6. **Record settlement** handles a single platform deposit or a normalized gateway or marketplace CSV. Create a separate Other assets clearing ledger first. Use the template below. Deductions must add up to gross less net. Fees, refunds and chargebacks debit Other expenses. Withholding and reserve balances debit Other assets. Confirm these classifications with your accountant. Record reserve releases separately. No provider-specific API is required.
7. **Payment simulator** uses named users and test data. An Owner grants time-limited consent. One user creates a draft and a different Owner approves. Simulate confirmation, failure or timeout. Resolve unknown status without sending again. Revoke access to cancel drafts and approvals. The feed shows confirmed simulations. Export approved instructions for review only. No funds move and no real bank credentials are used.

### Settlement CSV

Use UTF-8 and one row per payout. Enter all amounts as positive INR, or zero for unused deductions. Give each payout a unique company-wide reference. Bank and Clearing are ledger names.

```csv
Platform,Reference,Date,Bank,Clearing,Gross,Fees,Refunds,Withholding,Chargebacks,Reserve,Net
Shop,S-001,01/04/2026,Bank,Gateway,100,2,3,4,5,6,80
```


## 3.7 · Migrate a company

Choose **Books → Migrate** on the start screen. Use **Save templates** to create a sample folder and **CSV format** to check the group names. Replace the example rows with your exported data. This accepts normalized UTF-8 CSV files, with exact headings and quoted text where fields contain commas. Raw Tally backups and arbitrary XML exports need conversion first. Use new copies and keep your source books.

| File | Columns | Meaning |
|---|---|---|
| ledgers.csv | Ledger,Group,ClosingDr,ClosingCr | One row per ledger, using a built-in group. Put the expected closing balance on one side. Use 0 on one side for nil. Include every ledger you want in the new company. |
| vouchers.csv | Date,Type,Reference,Narration,Ledger,Dr/Cr,Amount | Use DD/MM/YYYY and one positive INR amount per row. Repeat the unique voucher reference across its balanced lines. |
| matches.csv (optional) | Date,Party,Bill,Payment,Amount | Use bill and payment voucher references for the same party. Enter in date order and combine multiple matches of the same pair on the same date. |

**Opening only** takes Opening vouchers on the start date. Use one reference per opening bill or advance. **Full history** includes openings and regular vouchers. Unsupported types block the batch and are listed by reference in a saveable issue report. Each file is limited to 16 MB and the voucher file to 50,000 data rows.

Check the staged counts, ledger and bank balances and open items against your source reports. Missing matches can leave the correct net balance but incorrect individual bills. Only create the new company after reviewing the preview. Source files stay untouched. Clearance history, old invoice PDFs, tax details and custom subgroups are outside this import.

## 3.8 · Orders and fulfilment

Choose **Trade & banking → Documents → New document**. Each document covers one item or service, with up to three decimal places in quantity and a total in whole paise. Use separate references for additional items. Convert a quotation, estimate or pro forma to an order or start directly with a sales or purchase order. Use a Customer for sales and a Supplier for purchases.

Open the order to **Deliver** or **Receive**. For example, deliver 3 and then 7 units, then invoice 3, 4 and 3 units. Cancelling the last invoice restores 3 delivered units to bill. Cancellation preserves the original and reverses the accounting voucher. Undo payment matches and cancel dependent documents first. Use **Return** on an order invoice for a credit or debit note. Match that note under Manage. A return does not automatically create a replacement order.

Only invoices and financial returns affect balances. Documents do not track stock or issue statutory GST invoices. Use chronological dates for each order.

## 3.9 · Design and export

Owners choose **Documents → Design** to preview a palette, Indian or international grouping, English or English plus Hindi labels, a footer, and QR, Code 128 or no identifier. QR contains document details. Code 128 encodes an ASCII reference of up to 36 characters. The bundled Noto Sans Devanagari font is distributed under the SIL Open Font License in static/OFL.txt.

New documents and invoices issued in the Trade & banking invoice form retain their original PDF in the company file. Earlier vouchers, imported entries and ordinary journal postings do not acquire retroactive PDFs. **Open to print** saves a PDF and opens the system viewer. **Email draft** saves an unsent .eml with the PDF attached. Review it and add a recipient in your mail client. Anyone with file access can read these documents. Keep exports private.
