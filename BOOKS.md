# Lakeside Books 6.9.1

Choose **Books → Create company**. Use one file per company, with the earliest posting date as the start. Financial-year shortcuts use April to March. The file is local and unencrypted. Choose **Company → Back up** for an encrypted snapshot. Use a fresh sample company before trying your own records.

6.6.0 introduces schema v8 with additive CA workspace, multi-user server, branch sync, Developer API, extensions/custom forms/reports, and UX tables with reversible `v8 → v7 → v6 → v5 → v4 → v3 → v2` rollback (`Company → Schema & migrations`).

## Books automation

**Reconcile a statement** — In Manage → Import centre, choose Bank and a destination, add a statement and double-click it. Choose Suggest matches & bills. Review the Match and Suggestion / bills columns, including any proposed splits. Exceptions filters the display only. Show all restores it. Clear suggestions keeps manual edits. The batch preview lists the proposed matches and allocations before approval.

Exact references take priority. A single uncleared entry of the same amount within the preceding three days can also be proposed. Confirm dates and counterparties yourself. The second side of a same-day two-ledger transfer can clear the first side when both banks and amounts agree. A customer or supplier payment can settle a single exact bill or all eligible bills when the totals match. Use Match payments for partial or custom splits. Separate identical transactions need manual review.

Select Remember manual assignments before applying a counter ledger to remember similar narration for the bank and direction. Suggestions use existing names and common descriptions such as rent, interest, charges, subscriptions, salary and EMI. Check classifications and split loan principal and interest manually where needed. Suggestions never create a ledger.

**Recurring vouchers** — Owners can create weekly, monthly, quarterly or yearly fixed Payment, Receipt and Journal schedules under Manage. Use separate schedules for recurring expenses, depreciation and provisions. Due drafts are prepared while the Owner has Books open or with Prepare due. Short months use the last available day. Closed dates are skipped. Stop schedule leaves existing drafts intact. Review amounts before posting.

**Bulk edit and post** — Owners can select drafts, change dates, substitute a ledger, replace narration text and post reviewed drafts together. Posted corrections lists eligible standard transactions in the current report period. Corrections reverse the original on its date and post a replacement, preserving the audit trail. An existing allocation class can assign project and cost-centre splits. Locked periods, matched payments, managed vouchers and linked records may require separate resolution.

**Reverse import batch** — Owners can reverse supported Import centre journal activity recorded since 6.9.0. Inspect the references and supply a date and reason. This undoes allocations and clearances made by the batch and records compensating vouchers together. Resolve later dependencies first. Linked workflows such as settlements and stock can block reversal. Master data, payroll records, GST snapshots, remembered rules and file receipts are retained. Use new references and corrected files for replacements. Keep a backup before importing.

## Import centre

Open **Books → Manage → Import centre**. Start with a company copy. Imports write only to the selected local company. The working database, watched files and local template/history store are unencrypted.

1. Choose a layout and **Blank CSV** for its headings. Fill it with values, keeping references, account numbers and leading zeroes as text. Dates use YYYY-MM-DD or day-first dates. Use INR amounts without currency symbols in journal and master files.
2. Select **Add files** or drop files onto the table where native drag and drop is available. Use CSV, TSV, XLS, XLSX or HTML tables. Limit each file to 16 MB, 50,000 rows and 512 columns. A batch accepts 100 files or 64 MB, whichever comes first. Keep each voucher together. All visible worksheets should use the chosen layout.
3. Auto detects standard headings. For a custom export, select its type and use **Map columns**. Double-click a field to enter its source heading. Use **Save / schedule** to retain the layout. To change files already in the table, select them and choose **Apply layout**. Check the bank and counter again after changing a layout.
4. Double-click a file to inspect rows. Preview runs the posting checks inside a transaction that is rolled back. Check file types, accounts and totals. A batch processes ledgers, items and employees before dependent files and statements last. **Approve batch** rechecks the input and commits together. Any error rolls back the entire batch. Re-preview if files or the company changed. Existing identical files are skipped. Corrections need a changed file and valid references. Import receipts stay in the company database.
5. **Inbox & history** shows pending, failed and processed files. Double-click for details. Select files to add them to a batch. If a source changed, remove the old selection and add the corrected file. Original files are never moved or deleted.

### Layouts and limits

- **Bank** — Choose one destination bank per statement or saved layout. An optional account ending must be identifiable in the statement. Include a Ledger column, set a default counter for a uniform file or assign different counters to selected rows. Exact voucher reference and amount matches clear eligible entries. Same-amount conflicts require review. Use Trade & banking for separate identical movements or charges. Overlapping movements already cleared are skipped. Review the net and the destination before approving.
- **Register** — Include Type on every row or pick Sales, Purchase, Debit Note or Credit Note explicitly. Use Date, Invoice, Party, Ledger and Taxable. Enter positive amounts and use a unique Line per item. Create the referenced ledgers first, including CGST, SGST, IGST or Cess when used. Imports post accounting entries only. Use Integrated orders & invoices for linked stock movements and tax events.
- **Ledgers, Customers and Suppliers** — Use existing group names. RenameTo retains an alias and Alias adds another name. Existing matching parties can receive updated contact, billing, shipping, credit days, limit and interest details. Supply Address with GSTIN or StateCode. Give separate opening balances or bills for party balances.
- **Opening balances, Trial balance and Outstanding bills** — Use asset, liability and equity ledgers at the company start date. Group Dr/Cr rows by balanced reference or supply separate Debit and Credit columns in Trial balance. Bills use a party, a capital or reserves offset, a reference, Dr/Cr and Amount. Exclude balances already represented by imported bills or stock.
- **Items, Prices and Opening stock** — Create items first. Defaults are FIFO and Batch. Price tiers use Listing and Minimum. Opening stock uses one unique reference per lot, Warehouse, Bin, the full lot Value and a Capital or Reserves ledger as the offset. It creates the stock location and a linked opening entry. Never count it again in the trial balance.
- **Employees, Attendance and Salaries** — Payroll permissions apply. Employee is the code. Check PF, ESI and PT applicability (Yes by default), tax regime, pay components and hours. Attendance updates an employee/day and supports overtime. Review leave balances separately. Salaries use effective dates.
- **Vouchers, Expenses and Fixed assets** — Provide stable references, never AUTO. Use Expenses for bank or cash purchases against operating or other expenses. Use Vouchers for employee reimbursements involving a payable. Fixed assets record paid acquisitions using Cost, Salvage and LifeMonths. They are not a historical depreciation migration.
- **Settlements** — Convert Razorpay, Stripe, Amazon, Flipkart or other exports into one INR row per payout. Map the platform, reference, date, bank, clearing, gross, deductions and net. Use positive fees, refunds, withholding, chargebacks and reserves. Convert minor units and combine payment-level exports before importing. No direct provider login or feed.
- **GST** — Use the GST worksheet layout below for one complete GSTIN, period and source per file, including GSTR-1 or GSTR-2B. Review replacements carefully. No portal filing.

### Scheduled folders

Owners can choose a dedicated folder in **Save / schedule**. Set the first local date and time, then select every minute, daily, weekly, monthly or an interval in days. Only the open, visible Books company scans under the configuring Owner. A missed run catches up once on reopening. Files must settle for 30 seconds. Use one folder per company, bank and layout. Keep unrelated files out of it. Scanning does not recurse into subfolders or follow file symlinks.

Review is the default. Optional automatic posting accepts fixed invoice types without item lines, expenses, settlements and standard Payment, Receipt, Contra or Journal vouchers. Enabling this grants anyone able to add files to that folder the ability to cause postings. Use a trusted local folder only. Each automatic file validates and commits separately. **Scan folders** runs enabled schedules immediately, including automatic posting. Delete a saved template to stop its watch. Folder settings, templates and inbox metadata are specific to this device, user and company file. Reconfigure after moving or restoring a company.

## Phase 6 · Developer API, plugins, customisation & UX (6.6.0)

- **Developer API v1 & read-only reporting driver** ([API.md](API.md), `Operations → Extensions, API & custom…`): query any schema v2–v8 company read-only via `ReportingDriver` (`?mode=ro`), issue scoped `/api/v1/` API keys, configure disabled-by-default HMAC-SHA256 webhooks with injectable transport, and export CSV/XML interchange payloads.
- **Permissioned extensions & TDL migration helper**: register declarative extensions (raw `.tdl`/`.tcp`/binary files are rejected), add typed custom fields (`text`, `number`, `date`, `money`, `choice`, `bool`) and validated custom voucher forms, build declarative saved reports with an AST-safe formula evaluator, pin favourite reports, and inspect `.tdl` snippets with the migration helper.
- **Command palette, dashboard, dark mode & sample company**: press `Ctrl+K` / `Cmd+K` for global search across commands, ledgers, aliases, vouchers, saved reports, custom forms, and stock items; inspect `Operations → Dashboard & diagnostics…`; toggle dark mode; track recent companies; launch an interactive sample company from the start screen; and gate outbound messages behind independent approval.

## Phase 5 · CA workspace, multi-user server & branch sync (6.1–6.3)

- **CA workspace** (`Operations → CA workspace…`): manage multiple client companies in a separate SQLite workspace store with strict reviewer isolation, deadlines, per-company closing checklists and review notes, delegated maker-checker approvals (`maker != approver`), and client-boundary batch checks.
- **Multi-user server** (`Operations → Multi-user server…`): stdlib-only HTTP server with SQLite WAL mode and per-company `RLock`, bearer-token sessions with Owner revocation, `Idempotency-Key` deduplication, `expected_seq` `409` optimistic concurrency protection, role checks, encrypted backup endpoint, and live monitoring stats.
- **Branch synchronisation** (`Operations → Branch sync…`): register and revoke branch devices, queue mutations in a durable outbox, exchange HMAC-SHA256 signed packages with inbox double-replay idempotency, resolve sync conflicts explicitly, and view a read-only consolidated Trial Balance across branches.

## Phase 4 · Indian taxation & statutory reporting (6.0.0)

- **Inward GST, RCM, Sec 17(5) & partial advances** (`Operations → Tax centre → Tax tools`): record inward GST with regular ITC, reverse charge (RCM output liability + ITC), Sec 17(5) blocked credit capitalization, specific-unit cess, Export/SEZ with payment (IGST), partial GST advance adjustments across invoices, and quarterly Composition CMP-08 summaries.
- **GSTR-1/1A/3B/2B & statutory ITC offset**: export offline GSTN-structured GSTR-1 and GSTR-3B JSON with SHA-256 digests, GSTR-1A amendment deltas, and GSTR-2B ITC CSV reconciliation. GSTR-3B applies strict Sec 49 / Rule 88A offset (RCM paid 100% in cash, IGST ITC exhausted first, no CGST↔SGST cross-utilization, and only matched & Eligible-reviewed 2B ITC claimed).
- **Shared TDS/TCS challans, certificates & FVU**: deposit one shared bank challan across multiple TDS/TCS entries (same TAN & tax type), export Form 16A/27D/131/133 working-copy PDFs, and generate/validate caret-delimited NSDL/Protean FVU (`FH`/`BH`/`CD`/`DD`) files offline.
- **MSME, Schedule III & statutory audit pack** (`Operations → Compliance → Statutory`): enforce Sec 15 (15d default, max 45d written agreement), calculate Sec 16 compound monthly interest (3× RBI Bank Rate), Sec 43B(h) disallowance, MCA MSME Form-1 CSV, complete Schedule III Division I Balance Sheet/P&L/Notes with ageing, and signed Form 3CD / MCA Rule 11(g) audit packs.

## Phase 3 · Job work, employees & payroll (5.7–6.0)

- **Job work & production extensions** (`Operations → Job work…`, `Operations → Inventory → More`): track Job Work Out (subcontractors) and Job Work In (off-balance-sheet customer custody), finish with fee capitalization, unused returns, process losses, GST Sec 143 (`> 365 days`) ageing alerts, partial production finish, WIP write-offs, order cancellation, and recursive multi-level MRP.
- **Employees & attendance** (`Operations → Employees & attendance…`): manage groups, shifts, effective-dated salary revisions, FY leave balances, bulk attendance, overtime, piece-rate production pay, and exact mid-month proration.
- **Payroll & compliance** (`Operations → Payroll & compliance…`): run idempotent payroll posting a single aggregate balanced journal, generate `fpdf2` payslip PDFs, recover employee advances, export bank advice CSV, process full & final settlements, enforce independent `payroll_access` permissions, and compute period/state-specific PF, ESI, PT, and TDS with EPFO ECR, ESIC, PT, and Form 24Q working papers.

## Phase 2 · Unified inventory, invoicing, orders, POS and GST (5.6.2)

- **Single-transaction multi-item invoices** (`Trade & banking → Integrated orders & invoices…`): sales invoices atomically deduct stock, record COGS, post revenue and outward GST, log a `Supply` event for GSTR-1/3B reconciliation, update customer outstanding, fulfil linked orders, and generate an archived bilingual PDF with QR code. Purchase invoices receive stock, allocate proportional landed freight, post inward GST Input (or reverse charge), update supplier outstanding, and reconcile control accounts in the same transaction.
- **Orders, reservations, returns & replacements**: multi-item sales and purchase orders automatically reserve free stock on save, support partial fulfilment across multiple invoices, and release holds on cancellation. Linked returns create partial or full Credit/Debit Notes reversing taxable value, GST, and optionally restocking/COGS with automatic allocation against the open bill; replacements issue linked outward movements cleanly.
- **Multiple party addresses** (`Trade & banking → Party addresses…`): store multiple billing and shipping addresses per customer or supplier and select them on commercial documents.
- **Integrated POS** (`Operations → Integrated POS…`): record shift-linked Cash, Card, and UPI counter sales and refunds that atomically update stock, COGS, GST, and drawer handover totals.
- **Fractional quantities, unit conversions, bulk serials & stock returns** (`Operations → Inventory → More`): track quantities in milli-units (3 decimal places), define base/alternate unit conversions (such as `kg` ↔ `g`), receive multiple serial numbers atomically, and post linked sales or purchase stock returns.

## Phase 1 · Core accounting and data integrity (5.6.1)

- **Permanent ledger IDs, safe renaming, aliases & archival** (`Manage → Manage ledgers`): every account receives an immutable `LDG-...` ID decoupled from its display name. Renaming updates display metadata without altering historical `journal` or `journal_lines` rows. Old names can be kept as aliases or reused by new ledgers. Archiving blocks new postings while preserving historical statements. Opening suspense review highlights non-zero clearing balances and blocks ₹0.01 imbalances.
- **Custom voucher types, numbering series & lifecycle** (`Manage → Voucher types & series`, `Manage → Drafts & scheduled`): Owners can add custom voucher types inheriting built-in accounting rules and configure automatic numbering series (`AUTO`) safe under concurrent saves. Vouchers can be saved as Draft, Optional, Postdated, or Auto-reversing, posted when due, and duplicated from any voucher detail dialog.
- **Comparative statements & full drill-down** (`Manage → Comparative report`): compare Trial balance, Profit & loss, and Balance sheet across any two periods including prior losses, year boundaries, and zero-activity periods. Double-click any ledger, `Cumulative earnings`, `Total`, or voucher reference to inspect lines, permanent IDs, linked documents, bank clearances, payment matches, and audit events.
- **Tamper-evident audit chain, signed exports & approvals** (`Company → Audit chain & exports`, `Company → Approvals`): every audit event is SHA-256 hash-chained, verifiable live, and exportable as an Ed25519 digitally signed JSON bundle. Sensitive actions (period unlock, voucher reversal, post voucher, rename ledger) support maker-checker approvals requiring an independent Owner. Reconstruct prior financial statements before any correction sequence or voucher.
- **Recovery codes & reversible upgrades** (`Company → Back up with recovery codes`, `Company → Access recovery codes`, `Company → Schema & migrations`): encrypted `.lsbak` archives support recovery codes alongside the backup password, Owners can generate single-use offline access recovery codes, and `v3 → v2` rollback verifies integrity cleanly.
- **Unified Books / Tally preview** (`Manage → Import register (unified)`, Tally Connect `Local Books` action): share normalized signed movements and source IDs (`BB-...` / `LS-...`) across Local Books and Tally with an explicit single destination and zero cross-destination fallback.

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


## Operations · 4.0–4.6

Back up the working file first. Use 5.6 on every computer opening that file. Earlier versions cannot enforce the new register checks. All features below work in the local book only. The selected reporting dates drive project results, forecasts and asset reports. Shift, FX and GST registers include all dates. Choose Activity for the inputs behind each movement. Work through a sample before using live records.

### 4.0 · Counter sales

Open a named shift with a cash ledger, a bank ledger for card and UPI, and the counted float. This count posts no opening voucher. Record the split amounts for each sale. To refund, enter a new reference, original sale reference and amounts within each remaining tender balance. Close with counted cash including float and net electronic receipts. Negative electronic totals are possible after a refund from a prior shift. Explain differences before handing over. Differences are recorded for review without adjusting the book. This is a simple non-tax counter workflow with one combined bank ledger.

### 4.1 · Projects & budgets

Name a project, category and profit centre. Define an allocation class for one project or a percentage split between two. Assign a posted reference once. Reversals follow the original. The unassigned row keeps the result tied to company profit. Budget and scenario entries use positive amounts and an In or Out direction. A scenario adds to actual profit only in the model. It never creates a voucher.

### 4.2 · Foreign currency

Enter two-decimal amounts and up to six decimal places for INR per unit. A dated rate belongs to the individual invoice, payment or revaluation. The journal stays in INR. Use Settle invoice for partial payments. Matching against historical cost records the realized difference. Revalue posts a temporary carrying adjustment and an automatic reversal the next day. Use dates in sequence and check for the future reversal before closing a year. The linked PDF is an INR accounting record with the foreign amount and rate in its description.

### 4.3 · Analysis and assets

Cash & forecasts reconciles cash and bank movements to changes in other account classes. Review net margin, cash coverage of liabilities, and open customer bills by age. Assumptions dated after the report end project the selected closing balance. Select an earlier end date to model a nearer forecast.

Acquire creates a new fixed-asset ledger and records a purchase from bank or cash. Enter cost, residual and useful life in months. Depreciate posts cumulative straight-line charges for completed months less earlier charges, directly against the asset. Dispose removes its remaining value and records proceeds and gain or loss. Post all intended charges first. A nonzero Difference means the register and ledger disagree. This schedule does not calculate statutory tax depreciation.

### 4.4 · Company tools

Use Company → Close year first. An Owner can split the most recently closed year into a separate opening file. Lakeside verifies ledger balances, carries open items by reference and copies the chart, user access and party profiles. The new opening date replaces historical item dates. Earlier documents, clearance status, operations and asset schedules remain only in the original file. Continue in the original for full continuity. Later postings, open shifts, unsettled FX and unapplied GST advances block a split.

Consolidate compares two local company trial balances as of a chosen date. Sign in to the second book if required. Optional elimination offsets one debit in company 1 against an equal credit in company 2 for this report. Reverse the company selection if necessary. Export the working paper as CSV. Neither source is modified. This is a two-book comparison, without currency translation or group ownership calculations.

### 4.5–4.6 · GST worksheets

These are local outward-supply accounting prototypes. An Owner records a supplier GSTIN, scheme, effective date and dated HSN/SAC percentage rules with the reviewed source. No rates are downloaded or built in. GSTIN validation is syntactic and cannot confirm registration status. Supply dates select a rule. A stored posting retains that version. Verify the supply date, place, classification, customer, taxable base, tax components, cess and total in the preview. Confirming posts to Books. Cancel to make changes.

Supported examples include simple same-state or interstate pricing, percentage cess, outward reverse charge, exempt and nil supplies, local composition, exports and qualifying SEZ supplies without payment, taxable advances and linked taxable credit or debit notes. The calculator rounds to paise. For a local odd paise split the remainder goes to the state or UT component. Apply advance uses the entire receipt against an open matching taxable invoice under the same rule, releasing its advance liability and provisional tax. Enter evidence references for export and SEZ worksheets.

These are not statutory invoices, filing utilities or eligibility decisions. Special tax timing, specific-unit cess, changing registration schemes, partial advance applications, composition liability calculations and paid-tax export routes need separate review. Have a qualified accountant validate rates and results before using them. Reference material includes the [GST rules on inclusive values](https://cbic-gst.gov.in/pdf/01012022-CGST-Rules-2017-amended_Part-A.pdf#page=34), [IGST Act](https://www.indiacode.nic.in/bitstream/123456789/2251/4/a2017-13.pdf#page=14) and [CGST Act](https://upload.indiacode.nic.in/showfile?actid=AC_CEN_2_2_00042_201712_1517807328102&filename=a2017-12.pdf&type=actfile#page=44). Check applicable amendments for each period.

## Tax centre

Open **Books → Operations → Tax centre**. Switch tasks with the menu at the top left. Use a backup copy and have your accountant check classifications and amounts. Protect company files, CSV exports and JSON bundles. They can contain PANs, GSTINs and commercial data in plain text. No tax records leave the computer through a portal connection.

### 4.7 · GST returns

Add a registration under GST worksheets. Select a month and use Import CSV for each source. Convert exports to this exact UTF-8 layout first. Each file replaces one complete source for one GSTIN and reporting month. Keep the originals. Import history identifies each revision. Review all listed issues before retrying. A rejected file changes nothing.

```csv
GSTIN,Period,Source,Date,Reference,PartyGSTIN,Base,CGST,SGST,IGST,Cess
27AAPFU0939F1ZV,2026-04,GSTR-1,01/04/2026,S-001,,1000,90,90,0,0
```

Use one row per document with signed INR values, zeroes for unused components, no thousands separators and up to two decimal places. Use SGST for state or UT tax. Combine item lines. References ignore case and leading/trailing spaces. Use a distinct reference for each outward document. Maximum 16 MB and 50,000 data lines.

- **GSTR-1** compares with GST worksheets, including signed notes and advance applications. Other sales journals are outside the comparison. **GSTR-1A** replaces same-reference values for this period or adds a document. Supply the revised amounts in full. Renumbering and prior-period amendments require manual review.
- **GSTR-3B** accepts one outward total per month. Use TOTAL as reference, a date within the month and blank PartyGSTIN. The draft uses the outward worksheet components only. It excludes input credits, other return tables and payment computations.
- **Purchases**, **GSTR-2B** and **IMS** require PartyGSTIN for each supplier. Purchases is a separately prepared register. Open a row to see date, party and component differences. Owners can record local decisions with reasons. Replacing an inward source requires fresh review. No IMS action or credit claim is sent.
- Annual covers April to March. A dash means missing data. Variances subtract the portal amount from books for comparable months. Check the month counts before using totals.

See [GST portal guidance on 1A](https://tutorial.gst.gov.in/userguide/returns/FAQs_Creation_of_Outward_Supplies_Return_in_GSTR-1A.htm) and [IMS](https://tutorial.gst.gov.in/downloads/news/final_faqs_on_ims_22_09_2024.pdf).

### 4.8 · E-documents

Select a saved GST worksheet. Give the request a unique ID. For road transport enter the vehicle without spaces, whole kilometres and destination PIN. Check applicability separately. Simulation produces fictional SIM numbers. External review tracks work you perform separately. Queued and Cancellation pending record intent only. No request is transmitted. The review JSON cannot be submitted directly to a portal.

Open a row and choose Save report to retain the payload, digest and history. For external outcomes, copy the acknowledgement_template object alone into a UTF-8 JSON file under 2 MB. Preserve request and digest. Set status to Generated, Rejected, Cancelled or Cancellation rejected. Enter the external acknowledgement reference in acknowledgement. For number use a 64-character hexadecimal IRN or 12-digit e-way bill number as text, empty for rejection and unchanged for cancellation. Retain original portal evidence. Lakeside checks consistency only and cannot authenticate the receipt.

On a timeout record Unknown and check the provider for the original request before continuing. Only a confirmed rejection permits retry. Resolve a linked e-way bill before recording invoice cancellation. Cancellation here does not reverse the underlying books. Provider testing still requires access to an approved [IRP sandbox](https://sandbox.einvoice6.gst.gov.in/) and [e-way bill services](https://docs.ewaybillgst.gov.in/apidocs/downloads/API-interoperableservices.pdf).

### 4.9 · TDS and TCS

Owners configure one annual rule per TAN, type and section/item, including the source of the rate. Use independently checked rules for ordinary resident non-salary deductions or collections. Enter all applicable vouchers in date order, including below-threshold amounts. Previous amounts come only from entries for this rule and PAN. A transaction must exceed the threshold. Full on crossing includes earlier amounts once, Excess only covers incremental excess and Per transaction compares each voucher separately. Calculations round to paise. Check statutory rounding separately.

Link one purchase for TDS or sale for TCS. Preview before posting. Positive amounts debit the party and credit the relevant payable. Use a correction for a tax difference. The owner enters the corrected total and reason. Tax entries keep their original bases and prevent direct source cancellation. Wrong bases, rule changes, special rates, salary, non-residents and multiple sections on one invoice require separate handling. Check open bills and payment allocations separately.

Record each challan once, against a single entry, using deposit date, seven-digit BSR and five-digit serial. This posts a bank payment. Avoid posting that movement again during statement import. Shared challans are unsupported. After full deposit an owner can record an externally issued certificate number. Certified entries are locked against local tax changes.

Quarterly groups by April-based year, quarter, TAN and type. The CSV is a working paper. Prepare the statutory file separately and run the applicable [Protean preparation and validation utilities](https://tinpan.proteantech.in/downloads/e-tds/eTDS-download-regular.html). Record FVU result saves the manual outcome, version, reference and report fingerprint. Keep the original report. Figures changed means repeat validation. Lakeside does not execute the utility or issue certificates.

Form hints switch on 1 April 2026 from 26Q and 27EQ to 140 and 143 for this subset. Check the applicable [Income Tax Department guidance](https://www.incometax.gov.in/iec/foportal/help/all-topics/e-filing-services/tax-payments) and [2026 rules](https://www.incometax.gov.in/iec/foportal/sites/default/files/2026-03/En-Notified-IT-Rules-2026-20-03-2026.pdf#page=160) for the actual transaction, including exceptions and transitions.

## Compliance

Back up the company first. Use version 5.6 on every computer opening it. Choose Books → Operations → Compliance. Report switches between views and Export CSV saves the current table.

**5.0 · Supplier dues and review extracts**. Owners record a dated supplier classification with evidence and a verified due date per bill. The report uses the classification at the invoice date and the balance after allocations through the selected end date. Unmatched credits are separate. Check the open balance in Outstanding. Due dates and classifications are fixed once recorded for the bill or effective date. Interest, disputes and legal deadlines need separate assessment.

Voucher lines use accounting dates and preserve reversal references. Edit history uses the UTC event timestamp. Set reporting dates to review older data. History starts when audit logging was enabled. Lakeside cannot reconstruct earlier edits or guarantee that an imported journal contains all original records.

Schedule III maps each ledger using its current group. Grouped balances summarises opening, period movement and closing amounts with debits positive. Both are review aids. Check year-close entries, maturity splits and all unmapped balances. These are partial Division I working papers. Divisions II and III, historical regulatory versions, prescribed notes and certified audit or filing outputs are unsupported. Refer to [Schedule III](https://upload.indiacode.nic.in/schedulefile?aid=AC_CEN_22_29_00008_201318_1517807327856&rid=10#page=6) and review with your accountant.

**5.1 · Filing review**. Add a draft and retain its case ID. An Owner can review, authorise or withdraw the case, then attach a document signed elsewhere and the external acknowledgement or rejection. Record the reference in the note. Decisions retain the current local user and day. An Owner can review their own draft. A second approver is not enforced. Download a copy through Review. The stored SHA-256 is checked on export. This checks file integrity only. Preserve original provider records separately.

Files up to 8 MB are stored inside the unencrypted company and accessible to company viewers. Only attach trusted PDF, XML, JSON, CSV, TXT or P7S files. Never attach keys or credentials. There is no signature validation, signing or transmission. Connected filing stays disabled pending provider access, professional review, sandbox tests and explicit submission approval.

## Inventory and production

Choose Books → Operations → Inventory. Stock reports run through the selected end date. Use View to switch reports. Confirm the quantity, destination and journal preview before saving. Corrections require a compensating movement where applicable. There is no general undo, return wizard or automatic link to POS, GST worksheets, documents, Tally or existing voucher imports. Do not record a sale or purchase twice. Test in a company copy before adopting the workflow. Continue in the same company across year close. Splitting a company with inventory movements is blocked to preserve cost layers.

**5.2 · Catalogue**. Owners add a unique SKU, group, category, optional variant and unique barcode. Each variant gets its own SKU. Use whole base units. A pack is a second unit with an integer conversion factor. For example, create one box of ten pieces and set a Retail price of ₹20 per piece starting on the first sale date. A minimum of 1 covers all quantities until a higher qualifying tier applies. The latest effective date within that tier wins. Already posted sales keep their price. Use new IDs for changed item definitions or recipes.

**5.3 · Stock**. Receive one box at ₹100 from a supplier. Enter the total purchase cost and any extra charges billed by that supplier. Sell three base units to a customer. With no additional charges, seven units worth ₹70 remain. This creates purchase and sales journals without GST. Each entry handles one SKU, lot and location. Use one unit per serial. A used serial cannot be reissued. Enter expiry as YYYY-MM-DD or leave blank consistently for that batch. The expiry date itself is usable. Transfer expired goods to quarantine. Trace lot shows locations, movements and customers. Count records the actual lot quantity. Explain shortages and value any surplus at its total additional cost. Use Receive for a new lot. A matching count posts nothing.

**5.4 · Valuation**. FIFO consumes the oldest company-wide SKU cost first. Moving average pools remaining cost by SKU. Batch average pools by SKU and lot. Quantities are tracked separately by location. Costs use integer paise and the last withdrawal absorbs rounding. Negative quantities are blocked. Earlier movements replay later cost layers, counts and production in day order, then entry order. Review additional journals dated to affected movements. An invalid later movement blocks the whole change. Use Controls to compare register value and WIP to the general ledger. Start without existing manual Stock control or Production WIP balances. Keep large histories backed up as replay time grows with movement count.

**5.5 · Availability**. Reserve against a customer and location. Supply the reservation ID on sale or release it separately. Free units exclude reservations, expired lots, quarantine, transit, consignment and customer-owned property. Shortfall includes remaining open production inputs and the reorder level. Transfer goods to transit or consignment with a named holder. Return to available stock before sale. Record customer-owned stock using Custody in and Custody out. It has no book value.

**5.6 · Production**. Create all input and output SKUs first. Under Production choose Bill of materials. For example, enter flour=5,sugar=2 and planned yield 10. Start an order for one or more batches. Consume the required quantities by lot. Each issue transfers cost to WIP. Overhead debits WIP against Conversion payable. Use separate recovery SKUs for scrap or by-products at an entered value up to current WIP. Finish once with the actual positive output quantity. All recipe inputs must have been issued. The remaining WIP moves to finished goods. Production shows planned and actual yield, remaining WIP and recoveries. There is no partial finish, complete write-off, order cancellation or recursive planning.


## TallyPrime migration

1. Keep a backup and export masters and all vouchers from one TallyPrime company for the same period. Use XML for the widest coverage. Save both files together. Binary backups cannot be read directly.
2. From the Books start screen, choose **Migrate from TallyPrime**. Select both files together for full history, or select masters alone for openings only. Never mix companies. Some exports omit company identity.
3. Compare the preview to Tally. Resolve missing ledgers, unknown ledger groups, conflicting voucher IDs and unbalanced openings in the source. Review every excluded voucher. Equal ledger balances cover accepted postings only. If a voucher is missing from the export, the comparison cannot detect it.
4. Confirm the company and opening date, then save to a new filename on a local disk with hard-link support. Working files are unencrypted. Reopen the company and use the migration history to inspect the report. Check the trial balance, bank reconciliation, open bills, stock, tax and payroll against Tally before switching.

Supported inputs include Tally XML, JSON with equivalent ledger and voucher field names, and normalized JSON with ledgers and vouchers containing lines. Normalized amounts are debit-positive unless tally_sign is true. Integer amount_paise and opening_paise are always debit-positive. Native amounts are debit-negative. If parsing fails, export XML.

The migration covers financial journals. Stock metadata does not reconstruct inventory movements, cost allocations or valuation. Opening bills are grouped by ledger. Check unmatched settlements manually. A bank instrument date alone does not mark a movement cleared. Tax returns and payroll registers require separate verification. If a previous migration is incomplete, repeat it to a fresh file and reconcile later edits independently.
