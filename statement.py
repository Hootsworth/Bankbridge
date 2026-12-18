import re, unicodedata
from itertools import zip_longest
from readers import sheets
from datetime import datetime, date
from decimal import Decimal, InvalidOperation
from openpyxl.utils.datetime import from_excel
from openpyxl.utils import get_column_letter


def clean(x):
    return (
        ""
        if x is None
        else unicodedata.normalize("NFC", str(x))
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .replace("\xa0", " ")
        .strip()
    )


def key(x):
    return re.sub("[^a-z0-9]", "", clean(x).lower())


aliases = {
    "date": "date|transactiondate|txndate|trandate|transdate|postingdate|transactiondatetime|txndatetime|txndt|transactiondt|bookdate|transactiondateandtime|txndateandtime|transactiondt|tranposteddate|trandt|transactionposteddate",
    "value": "valuedate|valuedt",
    "description": "remarksnarration|narrationremarks|description|transactiondescription|narration|particulars|remarks|transactionremarks|txndescription|transactionparticulars|details|transactiondetails|txndetails|transactionnarration|narrative|transaction|transactionnarrative|narrationdetails|transactionparticular|transactiondetailsremarks|txnnarration|descriptionremarks|transactionremark|particular",
    "ledger": "counterledger|counterpartyledger|partyledger|tallyledger|ledgername|ledger|oppositeledger",
    "txid": "tranid|txnid|transid",
    "ref": "chequenorefnumber|chequenoreferencenumber|chequenorefnumberoftenblank|chqnorefnumber|reference|referenceno|refno|chqrefno|chequeno|chqno|chequereferenceno|refnochequeno|chequerefno|chqrefnumber|utr|utrno|transactionid|chequenorefno|instrumentno|chequenumber|chqref|chqnorefno|refnumber|chequenoreferenceno|referencenumber|refchequeno|chequeinstrumentno",
    "out": "widthdrawalamt|widthdrawalamount|widthdrawal|withdrawlamt|withdrawlamount|withdrawalamtinr|payment|payments|paymentamount|withdrawals|withdrawal|withdrawalamt|withdrawalamount|debit|debited|debitamount|debitamt|dr|amountdr|dramount|withdrawaldr|withdrawalsdr|debitdr|paidout|debitwithdrawals|debitwithdrawal|debitamtinrs|withdrawalamountdr|debitamountdr|withdrawalamtdr|withdrawalamtinrs|withdrawalamountinrs|debitinrs|debits|withdrawalamountinr",
    "in": "receipt|receipts|reciept|reciepts|receiptamount|deposits|deposit|depositamt|depositamount|credit|credited|creditamount|creditamt|cr|amountcr|cramount|depositcr|depositscr|creditcr|paidin|creditdeposits|creditdeposit|creditamtinrs|depositamountcr|creditamountcr|depositamtcr|depositamountinrs|depositamtinrs|creditinrs|credits",
    "amount": "amount|transactionamount|txnamount|amt|transactionamt",
    "side": "drcr|crdr|debitcredit|creditdebit|type|transactiontype|txntype|drcrindicator|dc|cd|drcrindicator",
    "balance": "balance|closingbalance|availablebalance|runningbalance|balanceamt|balanceamount|balanceinr|balanceaftertransaction|closingbal|runningbal|bal|balanceinrs|balancecrdr|balancedrcr|balanceinaccountcurrency",
}
lookup = {a: k for k, v in aliases.items() for a in v.split("|")}


def columns(row):
    found = {}
    duplicates = set()
    for i, c in enumerate(row):
        name = lookup.get(key(c)) or lookup.get(re.sub("(inr|rs|rupees)$", "", key(c)))
        if name:
            if name in found:
                duplicates.add(name)
            found.setdefault(name, i)
    if "date" not in found and "value" in found:
        found["date"] = found["value"]
    if (
        "date" in found
        and "description" in found
        and ({"in", "out"} <= found.keys() or "amount" in found)
    ):
        if duplicates & {
            "date",
            "out",
            "in",
            "amount",
            "side",
            "description",
            "ledger",
            "balance",
        }:
            raise ValueError(
                f"Ambiguous column headings: {sorted(duplicates)}. Use Review → Map / Templates to choose a single column for each."
            )
        if "amount" in found and ("out" in found or "in" in found):
            raise ValueError(
                "Multiple amount layouts. Select the correct columns manually."
            )
        return found


def money(x):
    s = (
        re.sub(r"(?i)^(?:INR|Rs\.?|₹)\s*", "", clean(x))
        .replace("−", "-")
        .replace("–", "-")
        .strip()
    )
    if s in ("", "-", "--"):
        return Decimal(0)
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    if neg and s.startswith(("+", "-")):
        raise ValueError("Conflicting signs")
    if s.endswith("-") and not s.startswith(("+", "-")) and not neg:
        s = "-" + s[:-1]
    if not re.fullmatch(
        r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]+)?",
        s,
    ):
        raise ValueError("Check the amount format")
    n = Decimal(s.replace(",", ""))
    if abs(n) >= 10**14 or n != n.quantize(Decimal(".01")):
        raise ValueError("Check amount or paise")
    return -n if neg else n


MONTHS = "January February March April May June July August September October November December".split()
MONTH_INDEX = {
    label.casefold(): i
    for i, name in enumerate(MONTHS, 1)
    for label in (name, name[:3])
}
MONTH_INDEX["sept"] = 9


def display_date(iso):
    dt = date.fromisoformat(iso)
    return f"{dt.day:02} {MONTHS[dt.month-1][:3]} {dt.year:04}"


def day(x, epoch=None, month_first=False):
    """Normalise calendar dates without applying time zones or guessing US date order."""
    if isinstance(x, date):
        return x.isoformat()[:10]
    s = unicodedata.normalize("NFKC", clean(x)).lstrip("'").strip()
    if (
        epoch
        and re.fullmatch(r"[0-9]{5}(?:\.[0-9]+)?", s)
        and 20000 <= float(s) < 80000
    ):
        return from_excel(float(s), epoch).date().isoformat()
    if isinstance(x, float) and x.is_integer():
        s = str(int(x))
    s = re.sub(
        r"(?i)(?:[T\s]+)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:\s*(?:AM|PM))?(?:\s*(?:IST|UTC|Z|[+-]\d{2}:?\d{2}))?$",
        "",
        s,
    )
    s = re.sub(r"(?i)(?<=\d)(?:st|nd|rd|th)\b", "", s)
    s = re.sub(r"[–—‑−]", "-", s)
    s = re.sub(r"(?<=[0-9])(?=[a-zA-Z])|(?<=[a-zA-Z])(?=[0-9])", " ", s)
    parts = re.split(r"[\s./,\-]+", s)
    if len(parts) == 1 and re.fullmatch(r"[0-9]{8}", s):
        if 1900 <= int(s[:4]) <= 2199 and 1 <= int(s[4:6]) <= 12:
            parts = [s[:4], s[4:6], s[6:]]
        else:
            parts = [s[:2], s[2:4], s[4:]]
    if len(parts) == 3:
        a, b, c = parts
        if len(a) == 4 and a.isdecimal():
            y, m, d = a, b, c
        elif a.casefold() in MONTH_INDEX or (
            month_first and a.isdecimal() and b.isdecimal()
        ):
            m, d, y = a, b, c
        else:
            d, m, y = a, b, c
        if m.casefold() in MONTH_INDEX:
            m = str(MONTH_INDEX[m.casefold()])
        if (
            re.fullmatch(r"\d{1,2}", d)
            and re.fullmatch(r"\d{1,2}", m)
            and re.fullmatch(r"\d{2}|\d{4}", y)
        ):
            year = int(y)
            if len(y) == 2:
                year += 2000 if year < 69 else 1900
            try:
                return date(year, int(m), int(d)).isoformat()
            except ValueError:
                pass
    raise ValueError(
        f"Check date {clean(x)[:36]!r}. Use DD/MM/YYYY or choose month-first in Map columns."
    )


def parse(data, mapping=None):
    mapping = mapping or {}
    if mapping:
        from openpyxl.utils import column_index_from_string

        if (
            not str(mapping.get("header", "")).isdigit()
            or not 1 <= int(mapping["header"]) <= 50000
        ):
            raise ValueError(
                "Header row must be a number between 1 and 50000, such as 17."
            )
        mapped = {
            k: column_index_from_string(v.upper()) - 1
            for k, v in mapping.items()
            if k in aliases and v
        }
        if not {"date", "description"} <= mapped.keys() or not (
            {"in", "out"} <= mapped.keys() or "amount" in mapped
        ):
            raise ValueError(
                "Map date, narration and either debit and credit or amount"
            )
        if "amount" in mapped and ("out" in mapped or "in" in mapped):
            raise ValueError("Choose one amount layout only.")
        if len(set(mapped.values())) != len(mapped):
            raise ValueError("Use different columns for each field")
    result = []
    issues = []
    accounts = set()
    holders = set()
    headers = {}
    count = 0
    for name, rows, epoch in sheets(data):
        if mapping.get("sheet") and name != mapping["sheet"]:
            continue
        previous = ()
        mapped_header = None
        last_row = 0
        cols = None
        start = len(result)
        nonempty = False
        for i, row in enumerate(rows, 1):
            count += 1
            if len(row) > 512:
                raise ValueError("Remove columns beyond 512")
            if count > 50000:
                raise ValueError("Split files over 50,000 rows")
            line = " ".join(clean(x) for x in row if clean(x))
            if not line:
                continue
            nonempty = True
            if mapping and i == int(mapping["header"]):
                mapped_header = tuple(clean(x).casefold() for x in row)
                if max(mapped.values()) >= len(row):
                    raise ValueError(f"{name}: mapped columns exceed header width.")
                if (
                    mapping.get("signature")
                    and list(mapped_header) != mapping["signature"]
                ):
                    raise ValueError(
                        f"{name}: headings changed. Check the template or save a new one."
                    )
                width = len(row)
                cols = mapped
                headers[name] = i
                continue
            if (
                mapped_header
                and tuple(clean(x).casefold() for x in row) == mapped_header
            ):
                continue
            if re.fullmatch(
                r"(?i)(?:page\s*\d+\s*(?:(?:of|/)\s*\d+)?|[-_=* ]{4,})", line
            ):
                continue
            if not mapping and (
                not cols
                or any(
                    key(c)
                    in (
                        "date",
                        "txndate",
                        "transactiondate",
                        "trandate",
                        "valuedate",
                        "postingdate",
                        "transdate",
                        "txndt",
                    )
                    for c in row
                )
            ):
                header = None
                if (
                    not cols
                    and previous
                    and any(
                        key(c)
                        in (
                            "txn",
                            "transaction",
                            "tran",
                            "withdrawal",
                            "deposit",
                            "debit",
                            "credit",
                        )
                        for c in previous
                    )
                ):
                    combined = []
                    for a, b in zip_longest(previous, row, fillvalue=""):
                        joined = clean(a) + " " + clean(b)
                        combined.append(
                            joined
                            if key(joined) in lookup
                            else b if key(b) in lookup else a
                        )
                    header = columns(combined)
                if not header:
                    header = columns(row)
                if header:
                    width = len(row)
                    cols = header
                    headers.setdefault(name, i)
                    last_row = 0
                    continue
            if not cols:
                previous = row
                match = re.search(
                    r"(?i)\b(?:account|a\s*/?\s*c|acct)\s*(?:number|no\.?|#)\s*[:=-]?\s*([0-9xX*]{6,24})(?![\w.-])",
                    line,
                )
                if match:
                    if re.match(r"\s+\d", line[match.end() :]):
                        raise ValueError(
                            "Verify the full account number without spaces."
                        )
                    if len(match[1]) > 15 and any(
                        isinstance(x, (int, float)) for x in row
                    ):
                        raise ValueError(
                            "Store long account numbers as text to avoid lost digits."
                        )
                    accounts.add(match[1])
                m = re.match(
                    r"(?i)(?:account (?:holder(?: name)?|name)|customer name|name)\s*[:=-]?\s+(.+)",
                    line,
                )
                if m:
                    holders.add(m[1][:120])
                continue
            if re.match(
                r"(?i)^(?:account|a\s*/?\s*c|acct)\s*(?:number|no\.?|#)\s*[:=-]?\s*[0-9xX*]{6}",
                line,
            ):
                raise ValueError(
                    "Account information inside the transaction table. Separate accounts or remove repeated metadata."
                )
            get = lambda k: row[cols[k]] if k in cols and cols[k] < len(row) else None
            if re.match(
                r"(?i)^(?:grand total|totals?|opening balance|closing balance|statement summary|end of statement|\*{3,})(?:\s|$)",
                line,
            ) and not re.search(r"\d[/.-]\d{1,2}[/.-]\d", line):
                continue
            field_names = []
            try:
                if (
                    name == "Statement"
                    and epoch is None
                    and len(row) != width
                    and not (
                        last_row == i - 1
                        and clean(get("description"))
                        and sum(bool(clean(x)) for x in row) == 1
                    )
                ):
                    raise ValueError(
                        f"Expected {width} columns, found {len(row)}. Enclose amounts or text containing commas in double quotes"
                    )
                desc = clean(get("description"))
                if (
                    desc
                    and last_row == i - 1
                    and result
                    and not any(
                        clean(v) for j, v in enumerate(row) if j != cols["description"]
                    )
                ):
                    if re.match(
                        r"(?i)^(?:UPI/|NEFT/|IMPS/|UTR[:/]|REF[:/]|[0-9]{8,}$)", desc
                    ):
                        result[-1]["description"] += " " + desc
                        last_row = i
                        continue
                field_names = ["date"]
                dt = day(get("date"), epoch, mapping.get("month_first", False))
                field_names = ["description"]
                if not desc:
                    raise ValueError(
                        "Missing narration. Add a transaction description."
                    )
                if "out" in cols and "in" in cols:

                    def split_amount(field, expected):
                        field_names[:] = [field]
                        text = clean(get(field))
                        suffix = re.search(r"(?i)(dr|cr)\.?$", text)
                        if suffix and suffix[1].lower() != expected:
                            raise ValueError("Conflicting amount indicator")
                        return money(text[: suffix.start()] if suffix else text)

                    cr, dr = split_amount("in", "cr"), split_amount("out", "dr")
                    field_names = ["out", "in"]
                    if min(cr, dr) < 0 or bool(cr) == bool(dr):
                        raise ValueError("Expected one positive debit or credit")
                    amt = cr - dr
                else:
                    field_names = ["amount"]
                    val = clean(get("amount"))
                    suffix = re.search(r"(?i)(dr|cr)\.?$", val)
                    amt = money(val[: suffix.start()] if suffix else val)
                    field_names = ["amount", "side"]
                    side = key(get("side"))

                    def sign(s):
                        if s in ("d", "dr", "debit", "withdrawal", "debited"):
                            return -1
                        if s in ("c", "cr", "credit", "deposit", "credited"):
                            return 1
                        raise ValueError("Unknown debit/credit indicator")

                    if side or suffix:
                        direction = sign(side or key(suffix[1]))
                        if (
                            suffix
                            and sign(key(suffix[1])) != direction
                            or amt < 0
                            and direction > 0
                        ):
                            raise ValueError("Conflicting debit/credit")
                        amt = abs(amt) * direction
                    elif (
                        amt > 0
                        and not val.startswith("+")
                        and not mapping.get("signed")
                    ):
                        raise ValueError(
                            "Unsigned amount needs a debit/credit indicator"
                        )
                    if not amt:
                        raise ValueError("Zero amount")
                field_names = []
                if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", line):
                    raise ValueError("Invalid control character")
                last_row = i
                result.append(
                    dict(
                        sheet=name,
                        row=i,
                        date=dt,
                        description=desc,
                        supplied=clean(get("ledger")),
                        reference=clean(get("txid")) or clean(get("ref")),
                        balance=clean(get("balance")),
                        amount=f"{amt:.2f}",
                    )
                )
            except (ValueError, InvalidOperation) as e:
                if len(issues) < 100:
                    labels = {
                        "date": "Date",
                        "description": "Narration",
                        "in": "Credit",
                        "out": "Debit",
                        "amount": "Amount",
                        "side": "Dr/Cr",
                    }
                    cells = ", ".join(
                        f"{get_column_letter(cols[k]+1)}{i} {labels[k]} = {clean(get(k))[:50] or '(blank)'}"
                        for k in field_names
                        if k in cols
                    )
                    hint = (
                        " Enter one positive amount, e.g. 1250.50, and leave the other side blank."
                        if "in" in field_names or "out" in field_names
                        else (
                            " Use 1250.50 with Dr or Cr."
                            if "amount" in field_names
                            else " Use DD/MM/YYYY." if "date" in field_names else ""
                        )
                    )
                    issues.append(f"{name} · row {i} · {cells} — {e}.{hint}")
                elif len(issues) == 100:
                    issues.append(
                        "Showing the first 100 problems. Fix these and reopen the file."
                    )
        issues.extend(check_balances(result[start:]))
        if nonempty and len(result) == start:
            if name in headers:
                issues.append(
                    f"{name} — header found on row {headers[name]}, but no valid transactions below it. Check the row errors and column mapping."
                )
            else:
                issues.append(
                    f"{name} — no matching header found. Expected Date, Narration, Debit, Credit or Date, Narration, Amount, Dr/Cr. Use Review → Map / Templates to select the header row."
                )
    if len(accounts) > 1 or len(holders) > 1:
        raise ValueError("Separate the accounts into individual files")
    if not result and not issues:
        raise ValueError(
            f"Worksheet {mapping['sheet']!r} is absent, hidden or empty."
            if mapping.get("sheet")
            else "Empty statement. Include a header row and at least one transaction."
        )
    return dict(
        rows=result,
        headers=headers,
        issues=issues,
        account=next(iter(accounts), ""),
        holder=next(iter(holders), ""),
    )


def balance(s):
    suffix = re.search(r"(?i)(cr|dr)\.?$", s)
    if not suffix:
        return money(s)
    n = money(s[: suffix.start()])
    return -abs(n) if key(suffix[1]) == "dr" else n


def check_balances(rows):
    """Check adjacent balances in chronological or reverse statement order."""

    problems = []
    for r in rows:
        if r["balance"] in ("", "-", "--"):
            continue
        try:
            balance(r["balance"])
        except (ValueError, InvalidOperation):
            problems.append(
                f"{r['sheet']} · row {r['row']} — unrecognised balance {r['balance']!r}. Use 1250.50 or 1250.50 Dr"
            )
    if problems:
        return problems
    errors = [[], []]
    for a, b in zip(rows, rows[1:]):
        if any(r["balance"] in ("", "-", "--") for r in (a, b)):
            continue
        diff = balance(b["balance"]) - balance(a["balance"])
        if diff != Decimal(b["amount"]) or b["date"] < a["date"]:
            errors[0].append((a, b))
        if -diff != Decimal(a["amount"]) or b["date"] > a["date"]:
            errors[1].append((b, a))
    return [
        f"{r['sheet']} · row {r['row']} — running balance or date order mismatch. Previous row {prev['row']} ({prev['date']}) plus {r['amount']} gives {balance(prev['balance'])+Decimal(r['amount']):.2f}, found {r['balance']} on {r['date']}. Check dates, missing entries and debit/credit direction."
        for prev, r in min(errors, key=len)[:100]
    ]


def balance_summary(rows):
    """Infer endpoints only for a complete, unambiguous running balance chain."""
    if (
        not rows
        or len({r["sheet"] for r in rows}) != 1
        or any(r["balance"] in ("", "-", "--") for r in rows)
    ):
        return "Statement endpoints unavailable · need one sheet with complete running balances."
    candidates = set()
    for seq in (rows, rows[::-1]):
        try:
            if all(
                a["date"] <= b["date"]
                and balance(b["balance"]) - balance(a["balance"])
                == Decimal(b["amount"])
                for a, b in zip(seq, seq[1:])
            ):
                candidates.add(
                    (
                        balance(seq[0]["balance"]) - Decimal(seq[0]["amount"]),
                        balance(seq[-1]["balance"]),
                    )
                )
        except (ValueError, InvalidOperation):
            break
    if len(candidates) != 1:
        return "Statement endpoints unclear · check balance sequence."
    opening, closing = candidates.pop()
    return f"Statement only · inferred opening {opening:,.2f}    closing {closing:,.2f}"
