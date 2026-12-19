"""Database performance tuning (WAL, ANALYZE, index inspection) and large-company
100,000-voucher benchmark + concurrent writer stress test. Zero network calls."""

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import threading
import time

import books as b
import local_books as lb


def optimize_database(path):
    """Enable WAL mode, run ANALYZE and PRAGMA optimize, and return index/page stats."""
    db_path = Path(path).resolve()
    with closing(sqlite3.connect(str(db_path), timeout=30.0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        jmode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("ANALYZE")
        db.execute("PRAGMA optimize")
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        indexes = [
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL ORDER BY name"
            ).fetchall()
        ]
    return {
        "journal_mode": jmode,
        "page_count": pages,
        "page_size": page_size,
        "approx_size_bytes": pages * page_size,
        "indexes": indexes,
    }


def benchmark_large_company(path, *, voucher_count=100000, batch_size=5000):
    """Seed a company with voucher_count balanced entries, benchmark indexed reads,
    and verify concurrent WAL writers produce zero lock errors."""
    db_path = Path(path).resolve()
    if db_path.exists():
        raise ValueError(
            "Choose a new benchmark file. Synthetic vouchers must stay out of working companies."
        )
    lb.setup(db_path, "Scale Benchmark Co", "2024-04-01")

    with closing(sqlite3.connect(str(db_path), timeout=30.0)) as wdb:
        wdb.execute("PRAGMA journal_mode=WAL")
        wdb.execute("PRAGMA synchronous=NORMAL")

    t0 = time.perf_counter()
    with b.transaction(db_path, True) as db:
        meta = dict(db.execute("SELECT code, ledger_id FROM ledger_meta").fetchall())
        bank_id = meta["bank"]
        sales_id = meta["sales"]
        cash_id = meta["cash"]
        rent_id = meta["rent"]
        base_seq = db.execute("SELECT coalesce(max(seq), 0) FROM journal").fetchone()[0]
        start = date(2024, 4, 1)
        days = [
            (start + timedelta(days=i % 700)).isoformat() for i in range(voucher_count)
        ]

        j_rows = []
        jl_rows = []
        vk_rows = []
        seq = base_seq
        for i in range(voucher_count):
            seq += 1
            d = days[i]
            amt = 10000 + (i % 900) * 100
            if i % 2 == 0:
                lines_json = json.dumps([["bank", amt], ["sales", -amt]])
                j_rows.append(
                    (seq, f"bm-{seq:06d}", d, "Benchmark sale", lines_json, None)
                )
                jl_rows.append((seq, 1, "bank", bank_id, amt))
                jl_rows.append((seq, 2, "sales", sales_id, -amt))
                vk_rows.append((seq, "Sales"))
            else:
                lines_json = json.dumps([["cash", -amt], ["rent", amt]])
                j_rows.append(
                    (seq, f"bm-{seq:06d}", d, "Benchmark expense", lines_json, None)
                )
                jl_rows.append((seq, 1, "cash", cash_id, -amt))
                jl_rows.append((seq, 2, "rent", rent_id, amt))
                vk_rows.append((seq, "Payment"))

            if len(j_rows) >= batch_size:
                db.executemany(
                    "INSERT INTO journal(seq, ref, day, memo, lines, reversal) VALUES(?,?,?,?,?,?)",
                    j_rows,
                )
                db.executemany(
                    "INSERT INTO journal_lines(seq, line_no, account_code, ledger_id, amount) VALUES(?,?,?,?,?)",
                    jl_rows,
                )
                db.executemany(
                    "INSERT INTO voucher_kind(seq, kind) VALUES(?,?)", vk_rows
                )
                j_rows.clear()
                jl_rows.clear()
                vk_rows.clear()

        if j_rows:
            db.executemany(
                "INSERT INTO journal(seq, ref, day, memo, lines, reversal) VALUES(?,?,?,?,?,?)",
                j_rows,
            )
            db.executemany(
                "INSERT INTO journal_lines(seq, line_no, account_code, ledger_id, amount) VALUES(?,?,?,?,?)",
                jl_rows,
            )
            db.executemany("INSERT INTO voucher_kind(seq, kind) VALUES(?,?)", vk_rows)

        db.execute("ANALYZE")
    seed_ms = (time.perf_counter() - t0) * 1000.0

    # Benchmark indexed queries on read-only connection.
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")

        t1 = time.perf_counter()
        ledger_rows = db.execute(
            """SELECT j.day, j.ref, jl.amount
               FROM journal j
               JOIN journal_lines jl ON jl.seq=j.seq
               WHERE j.day BETWEEN ? AND ? AND jl.account_code=?
               ORDER BY j.day, j.seq""",
            ("2024-04-01", "2024-06-30", "bank"),
        ).fetchall()
        ledger_lookup_ms = (time.perf_counter() - t1) * 1000.0

        t2 = time.perf_counter()
        tb_rows = db.execute(
            "SELECT account_code, sum(amount) FROM journal_lines GROUP BY account_code"
        ).fetchall()
        trial_balance_ms = (time.perf_counter() - t2) * 1000.0

        t3 = time.perf_counter()
        daybook_page = db.execute(
            """SELECT seq, ref, day, memo FROM journal
               WHERE day BETWEEN ? AND ? ORDER BY day, seq LIMIT 200""",
            ("2025-01-01", "2025-03-31"),
        ).fetchall()
        daybook_page_ms = (time.perf_counter() - t3) * 1000.0

    # Concurrent writer stress test (4 threads x 5 vouchers = 20 concurrent posts).
    errors = []
    writer_lock = threading.Lock()

    def worker(wid):
        for n in range(5):
            ref = f"CONC-{wid}-{n}"
            for attempt in range(5):
                try:
                    b.post(
                        db_path,
                        [
                            {
                                "ref": ref,
                                "date": "2026-03-01",
                                "memo": f"Concurrent write {wid}/{n}",
                                "lines": [
                                    ("bank", "Dr", "10.00"),
                                    ("sales", "Cr", "10.00"),
                                ],
                            }
                        ],
                    )
                    break
                except sqlite3.OperationalError as exc:
                    if "locked" in str(exc).lower() and attempt < 4:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    with writer_lock:
                        errors.append(str(exc))
                    break
                except Exception as exc:
                    with writer_lock:
                        errors.append(str(exc))
                    break

    threads = [threading.Thread(target=worker, args=(w,)) for w in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        final_count = db.execute("SELECT count(*) FROM journal").fetchone()[0]

    return {
        "voucher_count": voucher_count,
        "final_voucher_count": final_count,
        "seed_ms": round(seed_ms, 2),
        "ledger_lookup_ms": round(ledger_lookup_ms, 2),
        "trial_balance_ms": round(trial_balance_ms, 2),
        "daybook_page_ms": round(daybook_page_ms, 2),
        "ledger_rows": len(ledger_rows),
        "tb_accounts": len(tb_rows),
        "daybook_page_rows": len(daybook_page),
        "concurrent_writers_ok": (not errors and final_count == voucher_count + 20),
        "concurrent_errors": errors,
    }
