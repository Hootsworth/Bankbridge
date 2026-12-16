# Bankbridge

[Download Bankbridge for Windows, macOS or Linux](https://bankbridge.wanderingzinnia64.chatgpt.site/) · [Release checksums](https://github.com/Hootsworth/Bankbridge/releases/latest/download/SHA256SUMS.txt)

Local INR bank statement converter and TallyPrime voucher sender. The Tally HTTP integration has been tested with simulated responses. Verify live posting on your own installation. Start with a copy of the company and compare the vouchers against the original statement before enabling automation.

## Download

[Get the latest release](https://github.com/Hootsworth/Bankbridge/releases/latest) and compare the archive digest with SHA256SUMS.txt. The portable builds include Python. They are unsigned by a commercial publisher and are not Apple-notarized. If your OS blocks an executable, use the source instructions below or consult your administrator.

- **Windows x64** — extract the ZIP and open Bankbridge.exe.
- **macOS** — choose arm64 for Apple silicon or x64 for Intel. Extract the tar.gz and open Bankbridge from Terminal with `./Bankbridge`.
- **Linux** — choose x64 or arm64 for your architecture, extract the tar.gz and run `./Bankbridge` in a terminal. Built on Ubuntu 22.04.
- Keep the terminal open and use http://127.0.0.1:5077 in your browser. Press Ctrl+C to quit. All platforms support local conversion. Direct posting requires TallyPrime's HTTP service on the same machine. Use XML export to move vouchers between computers.

## Setup

1. **Source installation only** — extract the source into a private, writable folder. Install Python 3.11 or later from python.org with the Python launcher or add Python to PATH. Double-click **start.bat**. The launcher installs dependencies with pip and opens http://127.0.0.1:5077. Keep the console open. On macOS use **start.command** for offline conversion.
2. Open the desired company in TallyPrime. Under F1 → Settings → Advanced Configuration enable the HTTP server on 9000. Keep it restricted to trusted local access. If using another port, set the TALLY_PORT environment variable before launching. See [Tally XML integration](https://help.tallysolutions.com/xml-integration/) and [voucher XML examples](https://help.tallysolutions.com/sample-xml/).
3. Click the connection badge to refresh company names. Select the exact company and an existing bank ledger directly under Bank Accounts, Bank OD A/c or Bank OCC A/c. Counter-ledgers must already exist. Verify that the ledger actually belongs to the identified account. The app checks names and bank group, not Tally's bank account number.
4. For an offline trial, upload static/sample.xlsx. Enter Demo Traders and Demo Bank. Assign Lotus Stores, Paper & Ink and Bank Charges to the three rows. Expect ₹22,500 in receipts and ₹1,285.40 in payments. Download XML. Keep fictional transactions out of live books.
5. For real files, verify the dates, totals, references, company and counter-ledgers. Send creates standard Payment and Receipt vouchers individually. Download XML is an alternative for manual import. Do not use both for the same entries.

## Automatic imports

Open **Account mapping & automation**. Add specific narration substrings and select Payment or Receipt plus a ledger for each. For example a Payment containing "monthly bank charges" can map to Bank Charges. Matching ignores case. Short or broad matches can misclassify transactions. Review the preview before saving. Manual row assignments apply to this upload only.

Save the mapping and enable auto-post for subsequent uploads only after validating in a test company. Uploading an eligible statement then sends all fully matched new rows immediately. No further prompt appears. The saved profile requires an exact full account number (8–20 digits) and holder in the preamble, one recognised transaction sheet, standard column detection and no unresolved rows. Use labels such as Account Number and Account Holder Name. Keep account numbers as text with leading zeros. To disable automation before uploading, tick **Pause automatic posting**, load the account statement and forget the mapping.

## File scope and limitations

- One account per file. Use visible sheets with one row per transaction, a single header row, day-first or ISO dates and INR amounts. The reader accepts ordinary XLSX, binary XLS and CSV up to 16 MB. Simple HTML table exports, TSV and UTF-16 text are also supported. Remove passwords and paste formula results as values into a copy. Split headers, blank rows, common page labels and repeated headings are recognised where possible. Check wrapped narrations carefully. Remove unrelated summaries or merged narration continuations. Hidden worksheets are skipped.
- Use Date, Narration, Debit, Credit and optionally Reference and Balance. Common synonyms are recognised. Amount with Dr/Cr is supported. Use **Map custom columns** for unusual layouts and explicitly confirm the sign convention for unsigned positive amounts. Blank rows and common totals are skipped. Adjacent running balances are checked when provided. Always compare totals and row counts with the source.
- Creates accounting vouchers with date, amount, bank and counter-ledger, narration, reference if detected and balance in narration if supplied. Additional columns, bank reconciliation allocations, contra transfers, bill matching, GST, cost centres and split entries require separate handling. Exclude transactions requiring those features.
- Duplicate checks use this installation's history of company, bank ledger, date, amount, reference and narration. Existing Tally entries, manual imports, edited descriptions and imports from another computer can escape detection. Separate genuine identical transactions using actual bank reference numbers. Never assume a file is new without checking Tally.
- A failure can leave a partial import. Stop the app, look up the BB- reference in voucher narrations and verify the ledger entries. For a packaged build run `Bankbridge.exe --reconcile` or `./Bankbridge --reconcile`. From a source installation run `.venv\Scripts\python.exe reconcile.py` on Windows. Mark POSTED only if present or ABSENT only after verifying it was never created. Restart and upload again. Confirmed rows are skipped.
- Keep ~/.bankbridge/bridge.sqlite private and backed up. It holds unencrypted account mappings, names, rules and hashed transaction identifiers. Moving or deleting it loses duplicate history. Existing source installations continue using the local bridge.sqlite if present. Before switching to a packaged version, close both apps and migrate the original file to the new location, preserving backups of both histories. Uploaded workbooks are processed locally. XML downloads contain sensitive financial information.
- To run tests install requirements plus xlwt==1.3.0 and run python -m unittest -v. The HTTP transport is simulated in tests.
