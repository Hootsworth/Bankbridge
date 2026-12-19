# Lakeside

[Independent accounting roadmap](ROADMAP.md) · [Books guide](BOOKS.md) · [Apache-2.0 licence](LICENSE)

Lakeside is an offline-first accounting desktop app. Choose Books for independent INR ledgers or Tally Connect for the existing TallyPrime integration. They use separate stores. Opening a company never migrates or synchronises it automatically.

## Lakeside Desktop 6.9.1

[Download for Windows, macOS and Linux](https://bankbridge.wanderingzinnia64.chatgpt.site/) · [GitHub releases](https://github.com/Hootsworth/Bankbridge/releases/latest)

Lakeside is a native desktop application for Indian bank statements, invoice imports, GST comparison and recurring TallyPrime vouchers. It uses local rules and SQLite, with no browser, web server, AI model or cloud account.

## Getting started

**Fixed in 6.9.1** — Open **Books → Migrate from TallyPrime** to [review masters and transactions together](BOOKS.md#tallyprime-migration). Check excluded vouchers and ledger balances before saving a new company. Existing companies are unchanged.

**New in 6.9.0** — [Books automation](BOOKS.md#books-automation) adds assisted bank reconciliation, recurring voucher drafts, bulk editing, posted corrections and journal batch reversal.

**New in 6.8.0** — In Books, open **Manage → Import centre** to preview multiple files, save column mappings and monitor an import folder. Approval is the default. Owners can enable direct posting for supported trusted layouts. [Import layouts and schedules](BOOKS.md#import-centre).

In Tally Connect, **Ledgers** reviews missing bank, party, invoice and tax ledgers with suggested groups and similar names. Check the selected company, verify party and GST settings and test in a company copy before posting.

**Fixed in 6.7.1** — Opening a dropdown no longer triggers repeated “popdown” error dialogs. Tally migration quarantines cancelled, optional and invalid vouchers, and resolves repeated references. Scheduled retention skips changed archives and symlinks. If you migrated with 6.7.0, compare your posted vouchers against the original export. Updating does not rewrite existing entries.

**New in 6.7.0** — Under Books → Operations → Company & collaboration, preview Tally XML or JSON exports and import supported records into a fresh company. Security & backups offers verified backup runs and encrypted vault copies. See [scope and recovery guidance](SECURITY.md).

**Upgrading from 2.6** — Close the old version and copy your company file before upgrading. Earlier versions cannot reopen upgraded books. Working files are unencrypted. Test on a copy.

**Trade & banking** — Track customer and supplier terms, enter invoices and returns, review overdue balances and draft reminders. Import statements directly into Books, reconcile bank entries, handle cheques and record gateway payouts. The payment simulator uses local test instructions only.

**In 6.6.0 (Phases 5 & 6)** — Schema v8 adds the multi-client CA workspace (strict reviewer isolation, closing checklists, review notes, delegated approvals), stdlib multi-user server (WAL, per-company `RLock`, bearer sessions, `Idempotency-Key`, `expected_seq` `409` guard), branch synchronisation (HMAC-SHA256 packages, inbox idempotency, conflict resolution, consolidated Trial Balance), Developer API v1 ([API.md](API.md)) with read-only `ReportingDriver`, scoped keys, HMAC webhooks and CSV/XML interchange, permissioned declarative extensions (rejecting raw `.tdl`/`.tcp`/binaries) with typed custom fields, voucher forms, AST-safe report designer and TDL helper, plus `Ctrl+K`/`Cmd+K` global command palette, dashboard & diagnostics, dark mode, recent companies, interactive sample company, approval-gated messaging, and reversible `v8 → v7 → v6 → v5 → v4 → v3 → v2` rollback.

**New in 6.0.0 (Phases 3 & 4)** — Schema v6 adds Job Work Out/In (with GST Sec 143 ageing) and E5 production extensions (partial finish, WIP write-off, cancel, multi-level MRP), employee management/attendance/effective-dated revisions, idempotent payroll with payslip PDFs, advances, bank advice, F&F settlements, period/state PF/ESI/PT/TDS with independent `payroll_access`, inward GST/RCM/Sec 17(5)/specific-unit cess, Export/SEZ with payment, partial GST advances, Composition CMP-08, GSTR-1/1A/3B/2B offline JSON with strict Sec 49/Rule 88A ITC offset, shared TDS/TCS challans, certificate PDFs, NSDL/Protean FVU generator/validator, MSME Sec 15/16/43B(h)/Form-1, Schedule III Division I Financial Statements, signed Form 3CD/MCA Rule 11(g) Audit Pack, reversible `v6 → v5 → v4 → v3 → v2` rollback, and the Windows updater rename-race fix.

**New in 5.6.2 (Phase 2)** — Schema v4 unifies inventory, multi-item invoicing/orders, POS, and GST into single atomic transactions: proportional landed freight, inward/outward GST (including RCM), GSTR-1/3B `Supply` events, bilingual PDF invoices with QR codes, automatic stock reservations with partial fulfilment, linked returns/replacements with auto-allocation, multiple party addresses, shift-linked integrated POS sales/refunds, fractional milli-unit stock quantities, unit conversions, bulk serial receipts, stock returns, and reversible `v4 → v3` rollback.

**New in 5.6.1 (Phase 1)** — Schema v3 with permanent ledger IDs, safe renaming, aliases, archival, custom voucher types, concurrent numbering series, drafts/optional/postdated/auto-reversing vouchers, duplication, comparative financial statements, full drill-down, SHA-256 tamper-evident audit chain, Ed25519 signed exports, maker-checker approvals, backup and Owner access recovery codes, reversible `v3 → v2` rollback, and unified Local Books / Tally preview.

**5.6** — Open Books → Operations → Inventory for item prices, lots, reservations, stock valuation and production. Use Compliance for supplier dues, audit exports, draft groupings and local filing evidence. Read [the operating guide](BOOKS.md#inventory-and-production) before posting. Back up first and use 5.6.2 on every computer. Online filing remains disabled.

**Tax centre** — Open Books → Operations → Tax centre. Compare monthly GST snapshots, review amendments and inward evidence, track e-document drafts and record TDS/TCS against posted vouchers. Read the [tax guide](BOOKS.md#tax-centre) before use. This is offline preparation only. There is no portal submission, official validation or certificate issuance.

**Operations** — In Books, choose Operations for split-tender counter sales, project results, FX settlements, cash forecasts, fixed assets, company comparison and GST worksheets. Read the [workflow guide](BOOKS.md) before posting. GST rules and classifications require professional review. There is no filing or automatic credit claim. Back up the company before upgrading and use the same app version on every computer.

**Documents and migration** — Choose Migrate on the Books start screen to preview opening balances or full history from normalized CSV exports. Use Trade & banking → Documents to issue quotes, convert orders, deliver or receive partial quantities, invoice and record returns. Owners can configure English or bilingual English and Hindi PDFs. See the [migration and document guide](BOOKS.md) for formats and limits.

**Desktop updates** — From a packaged 3.6, 3.9, 4.6, 4.9, 5.6, 5.6.1, 5.6.2 or 6.0.0 build use the version menu to check for updates. Earlier versions require one manual installation. Packaged builds check the public GitHub release API at startup and every eight hours. They send no accounting data. Use the version menu to disable automatic downloads or check manually. An update must match the platform, GitHub asset size, SHA-256 digest and declared version. Restart when prompted after saving open work. The updater retains the latest archive and verifies it again before installation. The updated copy runs under ~/.bankbridge/updates. The original launcher checks for the active version and stays available if startup fails. Source users update manually. This trusts GitHub and the repository publisher. There is no independent code signing. Keep backups before upgrading.

**Books controls** — Review Outstanding and use Manage → Match payments for full or partial settlements. Company contains access roles, audit history, period locks, encrypted backups and financial-year closing. Restore to a new file from the Books start screen. Keep passwords separately.

**Books** opens first. Create a company and save the private .lakeside file in a writable folder. Open Manage to add ledgers, subgroups, opening balances or local voucher CSVs. Enter vouchers with positive INR amounts on separate Dr and Cr lines. Pick a report and choose Year or enter From and To dates. Double-click a ledger to drill down. See the [Books guide](BOOKS.md) for the CSV layout and limitations.

**Tally Connect** has Import, Review, Tools and Automation. Use Import for bank statements, sales, purchases or GST comparison. Review contains ledger rules, split allocations and templates. Tools contains connection settings, diagnostics and logs. CSV pickers display a worked example and offer a blank template. Save issue reports locally and keep them private. Existing bank auto-post preferences remain in effect for normal statement imports.

**Before using real data** test with an example company. Back up the closed company file. Local books have no encryption, multi-user permissions or certified tax reporting. The two workspaces do not share ledgers, bank reconciliation or posting history. The application does not send local vouchers to Tally.

## Tally Connect

**Sales / Purchases** — Choose a company and one voucher type per file. Save the CSV template. Use Date, Invoice, Party, Ledger and Taxable as minimum columns. Enter separate CGST, SGST, IGST and Cess amounts as applicable, plus Total to cross-check. Positive amounts only, including Credit Note and Debit Note. Preserve invoice identifiers as text. For stock invoices include Item, Quantity, Unit and Rate. Discount is the line discount in rupees. Repeat party and invoice details with distinct Line values and line-level totals for multiple items. Use existing stock items with matching units. Avoid merged headings, formulas, summary rows, non-register tabs and custom voucher types.

Double-click a voucher to review. Select rows and choose Ledgers to review missing masters. Double-click to change groups or map similar names. Optional Address, State and GSTIN columns and the bill-wise option accompany new parties. Confirm registration, bill and tax settings in Tally after creation. Check and Post can also prompt for missing ledgers. Tally master creation is separate from voucher posting. If interrupted, refresh to see which masters were saved. Verify the selected group for each ledger, especially tax and bank ledgers. Stock items and units must already exist. Check reads local history, current masters and voucher references for one April–March period. Post checks again, then sends one voucher at a time. Tally controls voucher numbering. The source number is stored as Reference. Reopen the same register and select Resolve after checking uncertain writes. XML bypasses live checks. Confirm balances and statutory reports in a test company. Custom groups, GST classification, place of supply, batches, godowns, reverse charge, e-invoicing, rounding and custom numbering need separate verification. The importer uses supplied taxes and does not determine tax liability.

**GST comparison** — Choose Sales / GSTR-1 or Purchases / GSTR-2B. Select a book export and the matching return. Use a flat invoice-level sheet with Date, Invoice, GSTIN, Taxable and tax amounts, or supported JSON b2b or data.docdata.b2b invoices. Standard PAN-based GSTIN checks are local. Compare the same period. Repeated invoice keys require review. Only B2B invoices are covered. No filing, portal access or ITC eligibility determination.

**Automation** — Save fixed weekly, monthly, quarterly or yearly Journal, Payment or Receipt entries and select Review due. Month-end dates clamp to the last day and recover in longer months. Review old periods separately. Choose a watched folder for local Excel and CSV discovery. Files appear after two stable scans while Lakeside runs. Open them for review or dismiss without modifying the source. Schedules and the folder path are stored in the local unencrypted profile. Due entries and watched files require review. Ledger rules now accept inclusive minimum and maximum absolute amounts and a required-review option. Existing bank auto-post preferences still apply to normal uploads.

## Banking tools

1. **Diagnostics** reads the local XML service, open company, ledger group and bank entries. **Dry run** previews debits, credits and skipped rows. With a connection it validates the ready batch against fresh Tally data without sending an import. This cannot prove write access or detect every company restriction.
2. **Map / Templates** supports bank-style Excel and delimited registers. Enter the exact visible sheet name to skip cover sheets or leave blank for all. Enter the header row, inspect headings, then map column letters. Save a named template locally. On the next file select its name, click Load and Apply mapping. Unchanged templates check header text and positions. Review every custom import. Use positive receipts and negative payments for signed amounts.
3. **Split / Bills** requires connected ledgers. Select a row. For a net receipt of 980, add 1000 to a customer and -20 to fees. For bill settlement click Load bills first, choose a direct debtor or creditor and add one line per reference. Check the direction and any exact amount suggestion. Partial settlements are supported. A missing, stale, ambiguous or unsupported bill response can block settlement. Refresh Tally's pending bills if necessary. Verify allocations in a test company before use.
4. **Review drafts** saves local edits and allocations on request. Reopen the same statement in the same order and destination to restore. Drafts and templates are stored unencrypted in the profile. Duplicate overrides are never restored. Use Resolve pending for uncertain writes. Never clear a pending entry without checking Tally.
5. Reconciliation suggests clearance dates and infers statement endpoints where the balance sequence permits. Tally reconciliation dates are not written. Multiple April–March years pause automatic posting. Check the company's actual writable period yourself.

## Open the app

Extract the archive for your system. Open Lakeside.exe on Windows x64, Lakeside.app on an Apple silicon or Intel Mac, or run ./Lakeside on Linux x64 or ARM64. Python is included. Compare the SHA-256 digest with the release checksums. Builds lack publisher signatures and Apple notarization. If an executable is blocked, use the source setup or contact your administrator.

**Upgrading from Bankbridge** — Quit the old app and back up your database first. The package uses the same user profile and reads the existing history, including pending records. Source installations with an existing bridge.sqlite beside app.py continue using that file. If switching from a source installation, migrate the database to ~/.bankbridge/bridge.sqlite with both apps closed. Never overwrite another import history. Keep this file private. It holds unencrypted ledger mappings, account identifiers, activity and transaction fingerprints.

## Connect to TallyPrime

1. Open a test copy of the intended company on the same machine as Lakeside.
2. Try **F1 (Help) → Settings → Connectivity → Client/Server Configuration**. Set **TallyPrime acts as** to **Both** or **Server**, check the port (usually 9000) and save. If your version shows **Enable ODBC**, use **Yes** for that configuration. Another path is **Exchange → Data Synchronization**. See [Tally connectivity](https://help.tallysolutions.com/collections-using-tdl-query/) and [integration prerequisites](https://help.tallysolutions.com/pre-requisites-for-integrations/).
3. Lakeside checks the local XML service at startup and retries while offline. On Windows it can read common port settings in the standard TallyPrime installation folder. Use **Connection** for a custom port. The app never changes Tally settings. Keep the service restricted to trusted local access.
4. Verify the company and bank ledger. Direct posting uses the local Tally HTTP endpoint. On machines without TallyPrime, enter names manually and export XML for manual import. Live Tally integration was tested with simulated responses. Check your Tally version and configuration with a backup company before using live books.

## Review and post

- Open one INR account per statement. Supported formats include XLSX, XLS, CSV, TSV and simple HTML tables up to 16 MB, 50,000 rows and 512 columns. Remove passwords, flatten complex merges and paste formulas as values into a copy first. Check source totals and dates. Use **Map / Templates** for unusual headers.
- Lakeside recognises common date, amount, debit, credit, balance, reference and counter-ledger columns. In **Edit ledger**, assign one or several selected rows. Review suggestions based on names, ATM withdrawals, bank charges, cash deposits, salary, office rent and interest. Cash or bank counterparties under supported direct Tally groups produce Contra vouchers. Offline XML cannot infer Tally group membership.
- **New ledgers** lists missing names with suggested groups. Double-click to change the group or choose an existing ledger. Select individual rows or all, then confirm creation. This creates basic masters only. Complete tax, bill-wise or other additional details in Tally when needed.
- **Ledger rules** saves exact narration matches or directional keywords to an identified account. An exact full account number and holder on one recognised sheet are required. Remembering a new correction pauses saved automation until you enable it again. Optional auto-post only runs on new uploads when all new entries match saved rules and the Tally check succeeds. Choose **Pause auto-post** before opening a file to review it manually.
- **Check in Tally** reads bank entries over the statement dates. Compare potential duplicates under **Edit ledger**. Confirmed matches and locally posted entries stay out of the batch. **Post ready** includes all ready rows even when filtered. Check the count and target in the confirmation. Manual XML imports are outside local history.
- **Reconciliation** compares individual transactions and net movement over the imported date range. It lists unmatched Tally entries and statement exceptions. It does not certify opening or closing balances or set reconciliation dates in Tally. **Activity log** records runs, attempts and outcomes. Both reports can be saved.
- Large voucher collections, unusual ledger subgroups, manual voucher numbering, complex splits, nonstandard bill layouts, multicurrency, GST and cost centres may require manual review in Tally. A failed or incomplete voucher query blocks live posting. Repeated identical statement rows require distinct references or a corrected source.

## Cancel and recover a run

**Cancel run** stops before the next send. The current request may finish. Confirmed vouchers and ledger creations stay in Tally. There is no automatic rollback. Use **Post ready** to resume unsent entries.

If a previous run stopped on a pending row, reopen that file with the same company and bank. Choose **Resolve pending → Check in Tally**. Search the voucher narration for the displayed BB- reference. If present, choose **Already posted**. Only after confirming the voucher is absent and no other import is running, choose **Clear for retry**, verify the ledger, and use **Post ready**. Choose **Skip for now** to work on other rows. Never clear the whole database to retry a run.

## Run from source

Install Python 3.11 or 3.12 with Tk 8.6 or later. Use start.bat on Windows or start.command on macOS. On Linux install the matching python3-tk package, then use a virtual environment, install requirements.txt and run python app.py. For tests install xlwt==1.3.0 and run python -m unittest -v. The GitHub Actions build also tests the packaged application with a disposable pending row and the bundled sample. See .github/workflows/build.yml for native packaging.

### When the first row fails

The former browser client returned HTTP 400 for all import errors. It also compared the CREATED value literally, so a padded count could look like failure. A 400 from /api/post does not establish that the voucher was rejected. Check the prior BB- reference before any retry.

The desktop importer normalises Tally response counters, surfaces error text and records the outcome in Activity log. After an ambiguous reply it queries the bank ledger for the same day. An exact match by reference marker, amount, ledger and date stops the run and records the entry as present. Other uncertain results stay pending. Use Tally import log to inspect recent Tally.imp entries locally if that file is available. It may contain entries from other companies. Avoid sharing financial data in public issues.

### Duplicate checks in 1.3.1

The statement table and the Tally voucher response are separate sources. Lakeside now requests vouchers for the selected bank only. If Tally returns incomplete ledger details, it tries a broader read of that ledger automatically. If verification still fails, the statement stays open and the Activity log shows the first affected voucher when available. Check the voucher in Tally and then choose **Check in Tally**. Reconnecting is only needed for a lost connection. Live posting stays paused while results are uncertain. XML export does not verify duplicates by itself.

Spreadsheet headers may include Payment and Receipt (also Reciept). Ledger provides a suggested counter-ledger. Voucher and Status are display fields and cannot establish that a transaction is posted.

Dates default to Indian day-first order. For example, 01/04/2025 displays as 01 Apr 2025 and is sent as 20250401. Excel dates, ISO timestamps, English month names, dotted dates and day-first compact dates are supported. For US numeric statements select month-first under Map / Templates and specify the column letters. Check ambiguous dates in the preview before posting.

### Late statement headers and missing Tally dates in 1.6.0

Lakeside looks for the headings throughout the sheet and displays the detected header row. It recognises Remarks (Narration), Widthdrawal Amt and Withdrawal Amt. When Transaction Date, Value Date and Posted Date are present, it uses Transaction Date. It prefers Tran.ID and falls back to Cheque No / Ref Number when blank. If you previously mapped a different reference column, use the same manual mapping when checking old pending rows to retain the same transaction fingerprint.

The dates in the duplicate-check message are the requested statement range. A missing voucher date in Tally’s response is a different field. A voucher number is optional for this lookup. Lakeside checks the returned collection and can request a read-only [Day Book XML report](https://help.tallysolutions.com/sample-xml/) over the same dates when a voucher date is missing. This can include other ledger entries within the same company and period. Only entries for the selected bank are used. If coverage is uncertain, live posting remains paused.
