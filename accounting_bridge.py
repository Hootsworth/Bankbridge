"""Unified accounting interface across Local Books and TallyPrime.

Guarantees:
- Identical signed ledger movements (Dr positive, Cr negative paise) and shared source IDs
  regardless of destination.
- Explicit single destination (never retries or falls through to another company or system).
- Zero Tally imports or network access when targeting Local Books.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from threading import Event


def _to_paise(value):
    d = Decimal(str(value))
    if not d.is_finite():
        raise ValueError(f"Invalid amount: {value!r}")
    paise = d * 100
    if paise != int(paise):
        raise ValueError(f"Amount {value!r} exceeds two decimal places.")
    return int(paise)


def _fmt_paise(paise):
    neg = paise < 0
    val = abs(paise)
    return ("-" if neg else "") + f"{val // 100}.{val % 100:02d}"


@dataclass(frozen=True)
class Destination:
    kind: str  # "local" or "tally"
    company: str
    bank: str = ""
    path: Path | None = None
    port: int | None = None

    def __post_init__(self):
        if self.kind not in ("local", "tally"):
            raise ValueError("Destination kind must be 'local' or 'tally'.")
        if not isinstance(self.company, str) or not self.company.strip():
            raise ValueError("Destination company name is required.")
        if self.kind == "local":
            if self.path is None:
                raise ValueError("Local destination requires a company file path.")
            if self.port is not None:
                raise ValueError("Local destination must not specify a Tally port.")
        else:
            if not self.port or not isinstance(self.port, int) or not 1 <= self.port <= 65535:
                raise ValueError("Tally destination requires a valid port (1-65535).")
            if self.path is not None:
                raise ValueError("Tally destination must not specify a local file path.")

    @classmethod
    def local(cls, path, company=None, bank=""):
        import books as b

        p = Path(path).resolve()
        if not p.is_file():
            raise ValueError(f"Local company file not found: {p}")
        with b.transaction(p) as db:
            actual = db.execute("SELECT name FROM company").fetchone()[0]
        if company is not None and company.strip() and b.key(company) != b.key(actual):
            raise ValueError(
                f"Selected company ‘{company}’ does not match file ‘{actual}’. No entry was written."
            )
        return cls(kind="local", company=actual, bank=bank.strip(), path=p, port=None)

    @classmethod
    def tally(cls, company, port, bank=""):
        return cls(kind="tally", company=company.strip(), bank=bank.strip(), path=None, port=int(port))

    def label(self):
        if self.kind == "local":
            extra = f" · {self.bank}" if self.bank else ""
            return f"LOCAL BOOKS · {self.company}{extra} ({self.path.name})"
        extra = f" · {self.bank}" if self.bank else ""
        return f"TALLYPRIME · {self.company}{extra} (port {self.port})"


def normalize_bank_rows(rows, company, bank):
    """Convert engine.review() bank statement rows into destination-neutral balanced plans.

    Convention inside plans: integer paise, Debit positive, Credit negative.
    (Note: statement.py/engine.py bank rows have Receipt=+amount [Dr bank], Payment=-amount [Cr bank].)
    """
    plans = []
    for r in rows:
        if r.get("status") not in (None, "Ready"):
            continue
        amt_paise = _to_paise(r["amount"])
        if amt_paise == 0:
            raise ValueError(f"Row {r.get('row', '?')} has zero amount.")
        signed_paise = defaultdict(int)
        signed_paise[bank] += amt_paise
        if r.get("parts"):
            for ledger_name, part_val, _bill in r["parts"]:
                signed_paise[ledger_name] += _to_paise(part_val)
        else:
            counter = r.get("ledger", "").strip()
            if not counter:
                raise ValueError(
                    f"Row {r.get('row', '?')} is missing a counter-ledger."
                )
            signed_paise[counter] -= amt_paise
        if sum(signed_paise.values()) != 0:
            raise ValueError(
                f"Row {r.get('row', '?')} is unbalanced ({sum(signed_paise.values())} paise)."
            )
        source_id = "BB-" + r["id"][:12]
        lines = [
            [ledger, "Dr" if val > 0 else "Cr", _fmt_paise(abs(val))]
            for ledger, val in signed_paise.items()
            if val != 0
        ]
        memo_parts = [r.get("description", "").strip(), r.get("reference", "").strip(), source_id]
        memo = " | ".join(p for p in memo_parts if p)[:256]
        plans.append(
            dict(
                source_kind="bank",
                source_id=source_id,
                id=r["id"],
                company=company,
                bank=bank,
                date=r["date"],
                kind=r.get("kind") or ("Receipt" if amt_paise > 0 else "Payment"),
                ref=source_id,
                memo=memo,
                lines=lines,
                signed_paise=dict(signed_paise),
                raw=r,
            )
        )
    return plans


def normalize_register_plans(plans):
    """Convert registers.invoices() or routines.due() plans into destination-neutral balanced plans.

    Note: registers.py/routines.py use Tally sign convention (Dr negative, Cr positive Decimal).
    Here we negate into Books convention (Dr positive, Cr negative integer paise).
    """
    normalized = []
    for p in plans:
        signed_paise = defaultdict(int)
        for ledger_name, tally_val in p["entries"].items():
            # Negate Tally sign -> Dr positive, Cr negative
            signed_paise[ledger_name] += -_to_paise(tally_val)
        for item in p.get("items", []):
            # item = (name, q, unit, rate, disc, ledger, tally_value)
            ledger_name = item[-2]
            tally_val = item[-1]
            signed_paise[ledger_name] += -_to_paise(tally_val)
        if sum(signed_paise.values()) != 0:
            raise ValueError(
                f"Plan {p.get('number', '?')} is unbalanced ({sum(signed_paise.values())} paise)."
            )
        source_id = "LS-" + p["id"]
        lines = [
            [ledger, "Dr" if val > 0 else "Cr", _fmt_paise(abs(val))]
            for ledger, val in signed_paise.items()
            if val != 0
        ]
        base_note = p.get("note", "").strip()
        memo = (f"{base_note} | {source_id}" if base_note else source_id)[:256]
        normalized.append(
            dict(
                source_kind="register",
                source_id=source_id,
                id=p["id"],
                company=p["company"],
                bank="",
                date=p["date"],
                kind=p["kind"],
                ref=p["number"],
                memo=memo,
                lines=lines,
                signed_paise=dict(signed_paise),
                raw=p,
            )
        )
    return normalized


def preview(plans, destination):
    """Render a destination-explicit preview of normalized accounting plans."""
    if not isinstance(destination, Destination):
        raise ValueError("Pass a Destination instance.")
    lines = [
        f"Destination: {destination.label()}",
        "Read only · No vouchers written · No automatic fallback between destinations.",
        "",
    ]
    totals = Counter()
    for p in plans:
        dr_total = sum(v for v in p["signed_paise"].values() if v > 0)
        totals[p["kind"]] += dr_total
    if totals:
        lines.append(
            "Totals (INR)  "
            + "   ".join(f"{k} ₹{_fmt_paise(v)}" for k, v in sorted(totals.items()))
        )
    lines.append(f"Vouchers: {len(plans)}")
    lines.append("")
    for p in plans:
        lines.append(
            f"{p['date']} · {p['kind']} · {p['ref']} · Source {p['source_id']}"
        )
        for ledger, side, amt in p["lines"]:
            lines.append(f"  {side} {amt:>12}   {ledger}")
    return "\n".join(lines)


def _post_local(plans, destination):
    import books as b
    import local_books as lb

    if not plans:
        raise ValueError("No vouchers to post.")
    with b.transaction(destination.path) as db:
        actual_company = db.execute("SELECT name FROM company").fetchone()[0]
    if b.key(actual_company) != b.key(destination.company):
        raise ValueError(
            f"Destination company mismatch: expected ‘{destination.company}’, file is ‘{actual_company}’. Nothing written."
        )
    _, start, _, groups, accounts = lb.chart(destination.path)
    entries = []
    for p in plans:
        entries.append(
            dict(
                type=p["kind"],
                date=p["date"],
                ref=p["ref"],
                memo=p["memo"],
                lines=p["lines"],
                source=p["source_id"],
            )
        )
    seqs = []
    with b.transaction(destination.path, True) as db:
        seqs = lb._save_in_tx(db, entries, start, groups, accounts)
        import commerce

        if destination.bank and commerce.available(db):
            bank_code = b.resolve_account(db, destination.bank, allow_archived=False)
            for p, seq in zip(plans, seqs):
                if p["source_kind"] == "bank":
                    token = hashlib.sha256(
                        json.dumps(
                            [p["company"], destination.bank, p["source_id"]]
                        ).encode("utf-8")
                    ).hexdigest()
                    db.execute(
                        "INSERT OR IGNORE INTO cleared(bank, seq, day, identity) VALUES(?,?,?,?)",
                        (bank_code, seq, p["date"], token),
                    )
    return dict(
        destination="local",
        company=actual_company,
        path=str(destination.path),
        posted=len(seqs),
        seqs=seqs,
        source_ids=[p["source_id"] for p in plans],
    )


def _post_tally(plans, destination, *, journal, parsed=None, reviewed=None, cancel=None, progress=None):
    if journal is None:
        raise ValueError("Posting to Tally requires a Tally Connect journal.")
    if not plans:
        raise ValueError("No vouchers to post.")
    stop = cancel or Event()
    kinds = {p["source_kind"] for p in plans}
    if len(kinds) != 1:
        raise ValueError("Do not mix bank rows and register plans in one Tally call.")
    kind = kinds.pop()
    if kind == "bank":
        import engine as e

        if parsed is None:
            raise ValueError("Posting bank rows to Tally requires the parsed statement.")
        rows = reviewed if reviewed is not None else [p["raw"] for p in plans]
        msg = e.post(
            journal,
            parsed,
            destination.company,
            destination.bank,
            destination.port,
            rows,
            stop,
            progress or (lambda *_: None),
        )
        return dict(
            destination="tally",
            company=destination.company,
            port=destination.port,
            message=msg,
            source_ids=[p["source_id"] for p in plans],
        )
    import registers as reg

    raw_plans = [p["raw"] for p in plans]
    for p in raw_plans:
        if p["company"] != destination.company:
            raise ValueError(
                f"Plan company ‘{p['company']}’ does not match Tally destination ‘{destination.company}’."
            )
    msg = reg.post(journal, raw_plans, destination.port, stop)
    return dict(
        destination="tally",
        company=destination.company,
        port=destination.port,
        message=msg,
        source_ids=[p["source_id"] for p in plans],
    )


def post(
    plans,
    destination,
    *,
    journal=None,
    parsed=None,
    reviewed=None,
    cancel=None,
    progress=None,
):
    """Post plans to the single explicit destination.

    Never retries against another company or falls through to the other destination on error.
    """
    if not isinstance(destination, Destination):
        raise ValueError("Pass a Destination instance.")
    if destination.kind == "local":
        return _post_local(plans, destination)
    return _post_tally(
        plans,
        destination,
        journal=journal,
        parsed=parsed,
        reviewed=reviewed,
        cancel=cancel,
        progress=progress,
    )
