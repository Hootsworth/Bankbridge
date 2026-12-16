"""Resolve one uncertain import after manually checking TallyPrime."""

import sqlite3


def run(DB):
    with sqlite3.connect(DB) as db:
        rows = db.execute(
            "SELECT id,created FROM history WHERE status='pending'"
        ).fetchall()
        for rid, created in rows:
            print("BB-" + rid[:12], created, "UTC")
        if not rows:
            raise SystemExit("No pending imports.")
        ref = input(
            "After checking the voucher narration in Tally, enter the BB- reference: "
        ).strip()
        matches = [rid for rid, _ in rows if "BB-" + rid[:12] == ref]
        if len(matches) != 1:
            raise SystemExit("No unique match.")
        answer = input(
            "Type POSTED if present, or ABSENT if you verified no voucher exists: "
        )
        if answer == "POSTED":
            db.execute(
                "UPDATE history SET status='posted' WHERE id=? AND status='pending'",
                matches,
            )
        elif answer == "ABSENT":
            db.execute("DELETE FROM history WHERE id=? AND status='pending'", matches)
        else:
            raise SystemExit("Unchanged.")
        print("Updated local history. Reopen the statement.")


if __name__ == "__main__":
    from app import DB

    run(DB)
