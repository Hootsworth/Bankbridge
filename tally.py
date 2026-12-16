from xml.etree.ElementTree import Element, SubElement, tostring
from defusedxml.ElementTree import fromstring
from http.client import HTTPConnection
from decimal import Decimal
import os, re
from pathlib import Path
from datetime import datetime
from xml.etree.ElementTree import ParseError


def add(p, k, v=None, **attrs):
    node = SubElement(p, k, attrs)
    if v is not None:
        node.text = str(v)
    return node


def envelope(action, company=""):
    root = Element("ENVELOPE")
    h = add(root, "HEADER")
    add(h, "VERSION", "1")
    add(h, "TALLYREQUEST", action)
    body = add(root, "BODY")
    if action == "Import Data":
        body = add(body, "IMPORTDATA")
        desc = add(body, "REQUESTDESC")
        add(desc, "REPORTNAME", "Vouchers")
    else:
        add(h, "TYPE", "Collection")
        add(h, "ID", "BridgeCollection")
        desc = add(body, "DESC")
    sv = add(desc, "STATICVARIABLES")
    if company:
        add(sv, "SVCURRENTCOMPANY", company)
    if action == "Export":
        add(sv, "SVEXPORTFORMAT", "$$SysName:XML")
    return root, body, desc


def encode(root):
    data = tostring(root, encoding="utf-8", xml_declaration=True)
    fromstring(data)
    return data


def request(data, port=None, timeout=20):
    conn = HTTPConnection(
        "127.0.0.1", int(port or os.getenv("TALLY_PORT", "9000")), timeout=timeout
    )
    try:
        conn.request("POST", "/", data, {"Content-Type": "text/xml; charset=utf-8"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError("Tally HTTP error " + str(resp.status))
        raw = resp.read(32000001)
        if len(raw) > 32000000:
            raise ValueError(
                "Tally response too large. Select a shorter statement period."
            )
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raw = re.sub(r"<\?xml[^>]*\?>", "", raw.decode("utf-16")).encode()
        try:
            root = fromstring(re.sub(rb"&#0*4;", b"", raw))
        except ParseError as exc:
            raise ValueError(
                f"Tally returned HTTP 200 but no readable XML ({len(raw)} bytes). Check the selected port."
            ) from exc
        for n in root.iter():
            n.tag = n.tag.rsplit("}", 1)[-1].upper()
        if b"<IMPORTDATA>" not in data and (
            root.findtext(".//LINEERROR")
            or root.findtext(".//STATUS", "").strip() == "0"
        ):
            raise ValueError(reply_details(root))
        return root
    except OSError as e:
        raise ValueError(
            "Cannot reach TallyPrime. Check the local server and port."
        ) from e
    finally:
        conn.close()


def collection(kind, company="", port=None, timeout=20):
    root, body, desc = envelope("Export", company)
    col = add(
        add(add(desc, "TDL"), "TDLMESSAGE"),
        "COLLECTION",
        NAME="BridgeCollection",
        ISINITIALIZE="Yes",
    )
    add(col, "TYPE", kind)
    add(col, "NATIVEMETHOD", "Name, Parent" if company else "Name")
    response = request(encode(root), port, timeout)
    names = {}
    for item in response.iter(kind.upper()):
        name = item.get("NAME") or item.findtext("NAME")
        if name:
            names[name] = item.findtext("PARENT", "")
    if not names:
        raise ValueError(
            "No " + kind.lower() + " records returned. Open the company in TallyPrime."
        )
    return names


def vouchers(company, bank, rows):
    root, body, _ = envelope("Import Data", company)
    data = add(body, "REQUESTDATA")
    for row in rows:
        amount = Decimal(row["amount"])
        kind = row.get("kind") or ("Receipt" if amount > 0 else "Payment")
        v = add(
            add(data, "TALLYMESSAGE"),
            "VOUCHER",
            VCHTYPE=kind,
            ACTION="Create",
            OBJVIEW="Accounting Voucher View",
            REMOTEID=row["id"],
        )
        add(v, "DATE", row["date"].replace("-", ""))
        add(v, "EFFECTIVEDATE", row["date"].replace("-", ""))
        add(v, "VOUCHERTYPENAME", kind)
        add(v, "PERSISTEDVIEW", "Accounting Voucher View")
        add(v, "ISINVOICE", "No")
        if row["reference"]:
            add(v, "REFERENCE", row["reference"])
        note = row["description"]
        if row["balance"]:
            note += " | Balance: " + row["balance"]
        add(v, "NARRATION", note + " | BB-" + row["id"][:12])
        for ledger, value in [(bank, -amount), (row["ledger"], amount)]:
            entry = add(v, "ALLLEDGERENTRIES.LIST")
            add(entry, "LEDGERNAME", ledger)
            add(entry, "ISDEEMEDPOSITIVE", "Yes" if value < 0 else "No")
            add(entry, "AMOUNT", f"{value:.2f}")
    return encode(root)


COUNTERS = (
    "CREATED",
    "ERRORS",
    "EXCEPTIONS",
    "IGNORED",
    "ALTERED",
    "COMBINED",
    "CANCELLED",
    "DELETED",
)


class ImportIssue(ValueError):
    """A reply that did not establish exactly one clean creation."""


def reply_details(result):
    details = []
    for node in result.iter():
        if node.tag in (
            "ERROR",
            "LINEERROR",
            "MESSAGE",
            "ERRORMSG",
            "EXCEPTION",
            "ERRORMESSAGE",
            "DESC",
            "DATA",
            "RESPONSE",
            "REASON",
            "RESULT",
        ) and not len(node):
            t = (node.text or "").strip()
            if t and t not in details:
                details.append(t[:500])
    counts = []
    for tag in ("STATUS",) + COUNTERS + ("LASTVCHID", "VCHNUMBER"):
        values = [(node.text or "").strip() for node in result.iter(tag)]
        if values:
            counts.append(tag + "=" + ",".join(values)[:65])
    return (
        ("\n".join(details[:4]) or "Tally returned no error text.")
        + "\n"
        + ("   ".join(counts) or "No import counts. Reply type: " + result.tag)
    )


def receipt(result):
    counts = {}
    bad = False
    for k in COUNTERS:
        values = [(n.text or "").strip() for n in result.iter(k)]
        if len(values) > 1 or any(not re.fullmatch(r"[0-9]+", v) for v in values):
            bad = True
        elif values:
            counts[k] = int(values[0])
    failure = any(
        (el.text or "").strip()
        for k in ("LINEERROR", "ERROR", "ERRORMSG", "ERRORMESSAGE", "EXCEPTION")
        for el in result.iter(k)
    )
    if (
        bad
        or failure
        or any((el.text or "").strip() == "0" for el in result.iter("STATUS"))
        or counts.get("CREATED") != 1
        or any(counts.get(k, 0) for k in COUNTERS[1:])
    ):
        if counts.get("EXCEPTIONS"):
            reason = "Tally reported an exception. Check the voucher before resending."
        elif counts.get("IGNORED"):
            reason = "Tally ignored this entry. Check for an existing voucher or duplicate reference."
        elif counts.get("ALTERED") or counts.get("COMBINED"):
            reason = "Tally reported a change to an existing record. Do not resend it."
        elif counts.get("ERRORS"):
            reason = "Tally reported an import error."
        else:
            reason = "Tally did not confirm a single creation."
        raise ImportIssue(reason + "\n" + reply_details(result))
    return reply_details(result)


def send(data, port=None):
    return receipt(request(data, port))


def import_log(path=None):
    if not path:
        for key in ("ProgramFiles", "ProgramFiles(x86)"):
            if not os.getenv(key):
                continue
            candidate = Path(os.environ[key]) / "TallyPrime" / "tally.imp"
            if candidate.is_file():
                path = candidate
                break
    if not path:
        return ""
    with Path(path).open("rb") as f:
        bom = f.read(2)
        size = f.seek(0, 2)
        f.seek(max(0, (size - 16000) // 2 * 2))
        data = f.read(16000)
    enc = (
        "utf-16-le"
        if bom == b"\xff\xfe"
        else "utf-16-be" if bom == b"\xfe\xff" else "utf-8-sig"
    )
    return data.decode(enc, errors="replace").strip()


def detect(saved=None):
    """Only try a configured endpoint, known installation settings or the default."""
    ports = [saved or os.getenv("TALLY_PORT")]
    if not ports[0] and os.name == "nt":
        for var in ["ProgramFiles", "ProgramFiles(x86)"]:
            if not os.getenv(var):
                continue
            ini = Path(os.environ[var]) / "TallyPrime" / "tally.ini"
            try:
                text = ini.read_text(errors="ignore").replace("\x00", "")
                ports.extend(
                    re.findall(
                        r"(?im)^\s*(?:ServerPort|ODBCPort|Port)\s*=\s*(\d+)\s*$", text
                    )
                )
            except OSError:
                pass
    if not ports[0]:
        ports.append(9000)
    why = "No connection"
    for port in dict.fromkeys(ports):
        if not port:
            continue
        try:
            if not 1 <= int(port) <= 65535:
                raise ValueError("Invalid port")
            return int(port), sorted(collection("Company", port=int(port), timeout=3))
        except Exception as e:
            why = str(e)
    raise ValueError(why)


def create_ledger(company, name, group, port):
    if not group.strip() or not name.strip():
        raise ValueError("A name and group are required.")
    root, body, desc = envelope("Import Data", company)
    desc.find("REPORTNAME").text = "All Masters"
    ledger = add(
        add(add(body, "REQUESTDATA"), "TALLYMESSAGE"),
        "LEDGER",
        NAME=name,
        ACTION="Create",
    )
    add(ledger, "NAME", name)
    add(ledger, "PARENT", group)
    send(encode(root), port)


class VoucherReadError(ValueError):
    """A reachable service returned insufficient information for reconciliation."""


def voucher_query(company, bank, start, end, full=False):
    root, _, desc = envelope("Export", company)
    sv = desc.find("STATICVARIABLES")
    for key, d in [("SVFROMDATE", start), ("SVTODATE", end)]:
        add(sv, key, datetime.fromisoformat(d).strftime("%d-%b-%Y"), TYPE="Date")
    msg = add(add(desc, "TDL"), "TDLMESSAGE")
    col = add(msg, "COLLECTION", NAME="BridgeCollection", ISINITIALIZE="Yes")
    add(col, "TYPE", "Voucher : Ledger")
    # Bind the name as data, never interpolate a ledger name into a TDL expression.
    add(sv, "SVLEDGERNAME", bank)
    add(col, "CHILDOF", "##SVLedgerName")
    fields = [
        "Date",
        "MasterID",
        "VoucherNumber",
        "Reference",
        "Narration",
        "IsCancelled",
        "IsOptional",
        "VoucherTypeName",
        "AllLedgerEntries.LedgerName",
        "AllLedgerEntries.Amount",
        "LedgerEntries.LedgerName",
        "LedgerEntries.Amount",
    ]
    if full:
        fields = ["*", "AllLedgerEntries.*", "LedgerEntries.*"]
    for field in fields:
        add(col, "NATIVEMETHOD", field)
    return encode(root)


def _field(node, tag):
    return (node.findtext(tag) or node.get(tag) or "").strip()


def _entries(v, bank):
    # Accounting and invoice views may expose different lists for the same voucher.
    # Try each projection independently so a blank list cannot hide the populated one.
    for name in ("ALLLEDGERENTRIES", "LEDGERENTRIES"):
        entries = []
        for n in v.findall(name + ".LIST") + v.findall(name):
            nested = n.findall(name)
            for entry in nested or [n]:
                ledger = _field(entry, "LEDGERNAME")
                amount = _field(entry, "AMOUNT")
                if (
                    not ledger
                    and not amount
                    and not len(entry)
                    and not (entry.text or "").strip()
                ):
                    continue
                entries.append((ledger, amount))
        if not entries or any(not ledger for ledger, _ in entries):
            continue
        if any(ledger.casefold() == bank.casefold() for ledger, _ in entries):
            if all(
                amount
                for ledger, amount in entries
                if ledger.casefold() == bank.casefold()
            ):
                return entries
    raise VoucherReadError("missing bank ledger name or amount")


def _read_collection(result, bank, start, end, seen):
    from decimal import InvalidOperation
    from statement import money

    if result.tag != "COLLECTION" and result.find(".//COLLECTION") is None:
        raise VoucherReadError("No voucher collection in the reply.")
    records = []
    problems = []
    for v in result.iter("VOUCHER"):
        if any(
            _field(v, k).casefold() in ("yes", "true", "1")
            for k in ("ISCANCELLED", "ISOPTIONAL")
        ):
            continue
        dt = _field(v, "DATE")
        number = _field(v, "VOUCHERNUMBER") or _field(v, "MASTERID")
        try:
            if len(dt) == 8:
                dt = datetime.strptime(dt, "%Y%m%d").date().isoformat()
            else:
                dt = datetime.fromisoformat(dt).date().isoformat()
            if not start <= dt <= end:
                continue
            seen.append((_field(v, "MASTERID"), dt))
            entries = _entries(v, bank)
            for i, (name, raw) in enumerate(entries):
                if name.casefold() != bank.casefold():
                    continue
                if raw in ("-", "--"):
                    raise ValueError("blank bank amount")
                amount = -money(raw)
                records.append(
                    dict(
                        date=dt,
                        amount=f"{amount:.2f}",
                        reference=_field(v, "REFERENCE"),
                        description=_field(v, "NARRATION"),
                        ledger=", ".join(
                            n for j, (n, _) in enumerate(entries) if j != i
                        ),
                        number=number,
                    )
                )
        except (ValueError, InvalidOperation) as exc:
            label = _field(v, "VOUCHERTYPENAME") or v.get("VCHTYPE", "Voucher")
            problems.append(
                f"{label} #{number or '?'} · {dt or 'date unavailable'} · {exc}"
            )
    if problems:
        raise VoucherReadError(
            f"{len(problems)} incomplete voucher(s). First issue: {problems[0]}"
        )
    return records


def bank_entries(company, bank, start, end, port):
    """Read only the selected bank. Retry incomplete projections without any writes."""
    from collections import Counter

    first = []
    try:
        result = request(voucher_query(company, bank, start, end), port)
        return _read_collection(result, bank, start, end, first)
    except ValueError as exc:
        if isinstance(exc.__cause__, OSError):
            raise
        reason = str(exc)
    second = []
    try:
        result = request(voucher_query(company, bank, start, end, full=True), port)
        records = _read_collection(result, bank, start, end, second)
        if Counter(first) - Counter(second):
            raise VoucherReadError(
                "The second response omitted vouchers from the first."
            )
        return records
    except ValueError as exc:
        detail = str(exc)
        if detail != reason:
            detail = reason + "\nSecond read: " + detail
        raise VoucherReadError(
            f"Duplicate check paused for {bank} ({start} to {end}).\n{detail}"
        ) from exc
