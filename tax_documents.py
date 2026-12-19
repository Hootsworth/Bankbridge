"""Offline e-document preparation and evidence. No government or provider calls."""

import json, re
from pathlib import Path
from datetime import date
import books as b, operations as op
from tax_returns import fingerprint

KINDS = ("E-invoice", "E-way bill")
STATES = {
    "Draft": ("Queued", "Discarded"),
    "Queued": ("Generated", "Rejected", "Unknown"),
    "Unknown": ("Generated", "Rejected"),
    "Rejected": ("Queued", "Discarded"),
    "Generated": ("Cancellation pending",),
    "Cancellation pending": (
        "Cancelled",
        "Cancellation rejected",
        "Cancellation unknown",
    ),
    "Cancellation unknown": ("Cancelled", "Cancellation rejected"),
    "Cancellation rejected": ("Cancellation pending",),
}
ACK = ("Generated", "Rejected", "Cancelled", "Cancellation rejected")


def register(db):
    jobs = {
        r["ref"]: dict(r, status="Draft", history=[], number="")
        for r in op.events(db, "E-document")
    }
    for event in op.events(db, "E-status"):
        row = jobs[event["job"]]
        row["history"].append(event)
        row["status"] = event["status"]
        if event["status"] == "Generated":
            row["number"] = event["number"]
    return jobs


def prepare(
    path, job, invoice, kind, mode, description, vehicle="", distance="", destination=""
):
    if kind not in KINDS or mode not in ("Simulation", "External review"):
        raise ValueError("Choose a document and a review mode.")
    with op.edit(path) as db:
        src = op.find(db, "Supply", invoice)
        if src["type"] not in (
            "Taxable",
            "Credit note",
            "Debit note",
            "SEZ without payment",
            "Export without payment",
        ):
            raise ValueError(f"{src['type']} is not supported for this draft.")
        if (
            kind == "E-invoice"
            and not src["recipient"]
            and not src["type"].startswith("Export")
        ):
            raise ValueError("Select a registered recipient or an export worksheet.")
        details = {}
        if kind == "E-way bill":
            if not re.fullmatch("[A-Z0-9]{6,15}", vehicle.upper()):
                raise ValueError(
                    "Use a road vehicle number with 6–15 letters or digits and no spaces."
                )
            if not re.fullmatch("[1-9][0-9]{0,4}", distance):
                raise ValueError(
                    "Distance must be a positive whole number of kilometres."
                )
            if not re.fullmatch("[1-9][0-9]{5}", destination):
                raise ValueError("Enter the six-digit destination PIN.")
            details = dict(
                vehicle=vehicle.upper(),
                distance_km=int(distance),
                destination_pin=destination,
            )
        elif vehicle or distance or destination:
            raise ValueError("Leave transport fields blank for an e-invoice.")
        for r in register(db).values():
            if (
                kind == "E-way bill"
                and r["invoice"] == src["ref"]
                and r["mode"] == mode
                and r["document"] == "E-invoice"
                and r["status"]
                in ("Cancelled", "Cancellation pending", "Cancellation unknown")
            ):
                raise ValueError("Resolve the linked e-invoice cancellation first.")
            if (
                r["invoice"] == src["ref"]
                and r["document"] == kind
                and r["mode"] == mode
                and r["status"] not in ("Discarded",)
            ):
                raise ValueError(
                    f"Already tracked as {r['ref']} · {r['status']}. Review that request before retrying."
                )
        ref = db.execute(
            "SELECT ref FROM documents WHERE seq=?", (src["seq"],)
        ).fetchone()
        payload = dict(
            format="Lakeside review v1",
            mode=mode,
            request=b.key(job),
            document=kind,
            supplier=src["gstin"],
            recipient=src["recipient"],
            party=src["party"],
            reference=ref[0] if ref else invoice,
            date=src["day"],
            category=src["type"],
            place=src["place"],
            hsn=src["hsn"],
            description=b.label(description),
            original=src["original"],
            amounts_inr=dict(
                zip(
                    ("base", "cgst", "state_or_ut", "igst", "cess", "total"),
                    map(b.rupees, [*src["parts"], src["total"]]),
                )
            ),
            transport=details,
        )
        op.record(
            db,
            "E-document",
            job,
            date.today().isoformat(),
            document=kind,
            invoice=src["ref"],
            mode=mode,
            payload=payload,
            digest=fingerprint(payload),
        )


def transition(path, item, status, reason, receipt=None):
    with op.edit(path, owner=True) as db:
        jobs = register(db)
        row = jobs.get(item["ref"])
        if row != item:
            raise ValueError("Request status changed. Refresh before continuing.")
        if (
            status == "Queued"
            and row["document"] == "E-way bill"
            and any(
                r["invoice"] == row["invoice"]
                and r["mode"] == row["mode"]
                and r["document"] == "E-invoice"
                and r["status"]
                in ("Cancelled", "Cancellation pending", "Cancellation unknown")
                for r in jobs.values()
            )
        ):
            raise ValueError(
                "Resolve the linked e-invoice cancellation before retrying."
            )
        if status not in STATES.get(row["status"], ()):
            raise ValueError(
                f"Cannot change {row['status']} to {status}. Resolve unknown outcomes by checking provider status. Do not resubmit."
            )
        number = row["number"]
        sim = row["mode"] == "Simulation"
        if status in ACK:
            if sim:
                if receipt:
                    raise ValueError(
                        "External acknowledgements cannot be linked to a simulation."
                    )
                if status == "Generated":
                    number = "SIM-" + row["digest"][:16]
            else:
                if not isinstance(receipt, dict):
                    raise ValueError(
                        "Import the reviewed provider acknowledgement before changing status."
                    )
                for key, expected in (
                    ("request", row["ref"]),
                    ("digest", row["digest"]),
                    ("status", status),
                ):
                    if receipt.get(key) != expected:
                        raise ValueError(
                            f"Acknowledgement {key} does not match this request."
                        )
                number = receipt.get("number", "")
                if not isinstance(number, str):
                    raise ValueError("Document number must be text.")
                if status == "Generated":
                    pattern = (
                        r"[a-fA-F0-9]{64}"
                        if row["document"] == "E-invoice"
                        else r"[0-9]{12}"
                    )
                    if not re.fullmatch(pattern, number):
                        raise ValueError(
                            "Expected a 64-character hexadecimal IRN or 12-digit e-way bill number."
                        )
                    if any(
                        r["number"].lower() == number.lower() for r in jobs.values()
                    ):
                        raise ValueError(
                            "This document number already belongs to another request."
                        )
                elif number != row["number"]:
                    raise ValueError(
                        "Provider document number differs from the original."
                    )
                b.label(receipt.get("acknowledgement", ""))
                if len(json.dumps(receipt)) > 2_000_000:
                    raise ValueError("Acknowledgement exceeds 2 MB.")
        elif receipt:
            raise ValueError("Use an acknowledgement only to record a provider result.")
        if (
            status == "Cancellation pending"
            and row["document"] == "E-invoice"
            and any(
                r["invoice"] == row["invoice"]
                and r["mode"] == row["mode"]
                and r["document"] == "E-way bill"
                and r["status"] not in ("Cancelled", "Discarded", "Rejected")
                for r in jobs.values()
            )
        ):
            raise ValueError(
                "Resolve the linked e-way bill before recording invoice cancellation."
            )
        op.record(
            db,
            "E-status",
            fingerprint([row["ref"], len(row["history"]), status]),
            date.today().isoformat(),
            job=row["ref"],
            status=status,
            reason=b.label(reason),
            number=number,
            receipt=receipt,
        )


def acknowledgement(path):
    file = Path(path)
    if file.stat().st_size > 2_000_000:
        raise ValueError("Choose a JSON acknowledgement under 2 MB.")

    def fields(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError(
                "Duplicate keys in the acknowledgement. Check the provider export."
            )
        return dict(pairs)

    try:
        data = json.loads(
            file.read_text(encoding="utf-8-sig"), object_pairs_hook=fields
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Choose UTF-8 JSON. {exc}") from exc
    if not isinstance(data, dict) or data.get("status") not in ACK:
        raise ValueError(
            "Expected one acknowledgement with a recognized provider result."
        )
    return data
