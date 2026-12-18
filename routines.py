"""Local schedules and file discovery. No network or posting in the timer."""

import calendar, hashlib, json
from datetime import date, timedelta
from pathlib import Path
from statement import day, money
from registers import identity
from engine import norm


def schedule(company, name, start, period, debit, credit, amount, kind):
    if (
        not all(s.strip() for s in (company, name, debit, credit))
        or norm(debit) == norm(credit)
        or money(amount) <= 0
    ):
        raise ValueError(
            "Enter a name, distinct debit and credit ledgers and a positive amount."
        )
    if period not in ("Monthly", "Weekly", "Quarterly", "Yearly") or kind not in (
        "Journal",
        "Payment",
        "Receipt",
    ):
        raise ValueError("Invalid schedule")
    return dict(
        company=company,
        name=name,
        start=day(start),
        period=period,
        debit=debit,
        credit=credit,
        amount=str(money(amount)),
        kind=kind,
    )


def due(rules, history, today):
    result = []
    for rule in rules:
        first = date.fromisoformat(rule["start"])
        current = first
        i = 0
        while current <= today:
            dt = current.isoformat()
            number = rule["name"] + " / " + dt
            rid = identity(rule["company"], rule["kind"], "", number, dt)
            value = money(rule["amount"])
            if history.get(rid) != "posted":
                result.append(
                    dict(
                        date=dt,
                        id=rid,
                        company=rule["company"],
                        kind=rule["kind"],
                        party="",
                        gst="",
                        items=[],
                        entries={rule["debit"]: -value, rule["credit"]: value},
                        note=rule["name"],
                        number=number,
                    )
                )
            i += 1
            if rule["period"] == "Weekly":
                current = first + timedelta(weeks=i)
            else:
                y, m = divmod(
                    first.month
                    - 1
                    + i * {"Monthly": 1, "Quarterly": 3, "Yearly": 12}[rule["period"]],
                    12,
                )
                current = date(
                    first.year + y,
                    m + 1,
                    min(first.day, calendar.monthrange(first.year + y, m + 1)[1]),
                )
    return result


def scan(folder, previous):
    """Require identical file metadata on consecutive scans before offering a file."""
    state = {}
    ready = []
    for f in Path(folder).iterdir():
        if (
            f.name.startswith((".", "~"))
            or f.is_symlink()
            or not f.is_file()
            or f.suffix.lower() not in (".xlsx", ".xls", ".csv", ".tsv")
        ):
            continue
        stat = f.stat()
        if 0 < stat.st_size <= 16 * 1024**2:
            token = hashlib.sha256(
                json.dumps([str(f), stat.st_size, stat.st_mtime_ns]).encode()
            ).hexdigest()
            state[token] = str(f)
            if token in previous:
                ready.append((token, f))
    return state, sorted(ready, key=lambda item: item[1].name)
