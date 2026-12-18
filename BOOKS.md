# Standalone Books developer preview

This prototype is separate from Lakeside Desktop 1.9. It runs on Python 3.11 or 3.12 using only the standard library. It opens no network connections. Use fictional data in a fresh file. Do not use this preview as your official ledger.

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
