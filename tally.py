from xml.etree.ElementTree import Element, SubElement, tostring
from defusedxml.ElementTree import fromstring
from http.client import HTTPConnection
from decimal import Decimal
import os, re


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


def request(data):
    conn = HTTPConnection("127.0.0.1", int(os.getenv("TALLY_PORT", "9000")), timeout=15)
    try:
        conn.request("POST", "/", data, {"Content-Type": "text/xml; charset=utf-8"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError("Tally HTTP error " + str(resp.status))
        raw = resp.read(32000000)
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raw = raw.decode("utf-16").encode()
        root = fromstring(re.sub(rb"&#0*4;", b"", raw))
        error = root.findtext(".//LINEERROR")
        if error or root.findtext(".//STATUS") == "0":
            raise ValueError(error or "Tally rejected request")
        return root
    except OSError as e:
        raise ValueError(
            "Cannot reach TallyPrime. Check the local server and port."
        ) from e
    finally:
        conn.close()


def collection(kind, company=""):
    root, body, desc = envelope("Export", company)
    col = add(
        add(add(desc, "TDL"), "TDLMESSAGE"),
        "COLLECTION",
        NAME="BridgeCollection",
        ISINITIALIZE="Yes",
    )
    add(col, "TYPE", kind)
    add(col, "NATIVEMETHOD", "Name, Parent" if company else "Name")
    response = request(encode(root))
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
        kind = "Receipt" if amount > 0 else "Payment"
        v = add(
            add(data, "TALLYMESSAGE"),
            "VOUCHER",
            VCHTYPE=kind,
            ACTION="Create",
            OBJVIEW="Accounting Voucher View",
            REMOTEID=row["id"],
        )
        add(v, "DATE", row["date"].replace("-", ""))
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


def send(data):
    result = request(data)
    if result.findtext(".//CREATED") != "1" or any(
        int(result.findtext(".//" + tag, "0"))
        for tag in [
            "ERRORS",
            "EXCEPTIONS",
            "IGNORED",
            "ALTERED",
            "CANCELLED",
            "DELETED",
        ]
    ):
        raise ValueError("Expected one created voucher. Check the Tally import log.")
