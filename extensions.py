"""Plugin ecosystem (G5): permissioned extensions, typed custom fields, custom voucher forms,
declarative report designer with AST-safe formula evaluator, and TDL migration analyzer.
Stdlib-only, zero Tally imports. Never executes arbitrary TDL/TCP binaries."""

import ast
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import re

import books as b
import controls as ctl

ALLOWED_PERMISSIONS = (
    "read_reports",
    "read_masters",
    "write_custom_fields",
    "register_report",
    "register_voucher_form",
    "export_data",
)
ENTITIES = ("ledger", "voucher", "item", "employee")
FIELD_TYPES = ("text", "number", "date", "money", "choice", "bool")
REPORT_SOURCES = ("journal", "ledgers", "outstanding")


# ---------------------------------------------------------------------------
# Permissioned Extensions
# ---------------------------------------------------------------------------

def install_extension(path, ext_id, name, version, permissions, manifest, *, author=""):
    eid = b.key(ext_id)
    if not isinstance(manifest, dict):
        raise ValueError("Extension manifest must be a JSON object.")
    fmt = str(manifest.get("format", "declarative")).lower()
    if fmt in ("tdl", "tcp", "binary", "exe", "dll", "so"):
        raise ValueError(
            "Binary and raw TDL/TCP plugins are not executed by Lakeside. "
            "Use analyze_tdl_snippet() to port them to declarative extensions."
        )
    perms = sorted({str(p).strip() for p in permissions})
    bad = [p for p in perms if p not in ALLOWED_PERMISSIONS]
    if bad:
        raise ValueError(f"Unknown extension permissions: {bad}.")
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT OR REPLACE INTO extensions(
                ext_id, name, version, author, permissions_json, manifest_json, enabled, installed_by
            ) VALUES(?,?,?,?,?,?,1,?)""",
            (eid, b.label(name), b.label(version), author.strip(), json.dumps(perms), json.dumps(manifest), actor),
        )
        ctl.audit(db, "Extension installed", f"{eid} v{version} · perms={','.join(perms)}")
        return dict(ext_id=eid, name=b.label(name), version=version, permissions=perms, enabled=True)


def set_extension_enabled(path, ext_id, enabled):
    eid = b.key(ext_id)
    with b.transaction(path, True, owner=True) as db:
        cur = db.execute(
            "UPDATE extensions SET enabled=? WHERE ext_id=?", (1 if enabled else 0, eid)
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown extension {ext_id!r}.")
        ctl.audit(db, "Extension toggled", f"{eid} · enabled={bool(enabled)}")
        return dict(ext_id=eid, enabled=bool(enabled))


def list_extensions(path):
    with b.transaction(path) as db:
        rows = db.execute(
            "SELECT ext_id, name, version, author, permissions_json, manifest_json, enabled, installed_by FROM extensions ORDER BY ext_id"
        ).fetchall()
        return [
            dict(
                ext_id=r[0], name=r[1], version=r[2], author=r[3],
                permissions=json.loads(r[4]), manifest=json.loads(r[5]),
                enabled=bool(r[6]), installed_by=r[7],
            )
            for r in rows
        ]


def require_extension_permission(db, ext_id, permission):
    row = db.execute(
        "SELECT permissions_json, enabled FROM extensions WHERE ext_id=?", (b.key(ext_id),)
    ).fetchone()
    if not row or not row[1]:
        raise PermissionError(f"Extension {ext_id!r} is missing or disabled.")
    perms = json.loads(row[0])
    if permission not in perms:
        raise PermissionError(f"Extension {ext_id!r} lacks permission {permission!r}.")
    return True


# ---------------------------------------------------------------------------
# Typed Custom Fields
# ---------------------------------------------------------------------------

def _validate_field_value(field_type, choices, value):
    s = str(value).strip()
    if field_type == "text":
        return s
    if field_type == "number":
        try:
            Decimal(s)
        except InvalidOperation as exc:
            raise ValueError(f"Value {value!r} is not a valid number.") from exc
        return s
    if field_type == "date":
        return b.iso(s)
    if field_type == "money":
        if not re.fullmatch(r"-?[0-9]{1,14}(?:\.[0-9]{1,2})?", s):
            raise ValueError(f"Value {value!r} must be a valid INR amount (max 2 decimals).")
        return s
    if field_type == "choice":
        if s not in choices:
            raise ValueError(f"Value {value!r} must be one of {choices}.")
        return s
    if field_type == "bool":
        low = s.lower()
        if low not in ("true", "false", "1", "0", "yes", "no"):
            raise ValueError(f"Value {value!r} must be true/false.")
        return "true" if low in ("true", "1", "yes") else "false"
    raise ValueError(f"Unsupported field type {field_type!r}.")


def define_custom_field(
    path,
    entity_type,
    field_key,
    label,
    field_type,
    *,
    required=False,
    choices=None,
    default_value="",
):
    if entity_type not in ENTITIES:
        raise ValueError(f"entity_type must be one of {ENTITIES}.")
    if field_type not in FIELD_TYPES:
        raise ValueError(f"field_type must be one of {FIELD_TYPES}.")
    fkey = b.key(field_key).replace(" ", "_")
    ch = list(choices or [])
    if field_type == "choice" and not ch:
        raise ValueError("Choice fields require a non-empty choices list.")
    if default_value != "":
        default_value = _validate_field_value(field_type, ch, default_value)
    with b.transaction(path, True, owner=True) as db:
        db.execute(
            """INSERT OR REPLACE INTO custom_fields(
                entity_type, field_key, label, field_type, required, choices_json, default_value, active
            ) VALUES(?,?,?,?,?,?,?,1)""",
            (entity_type, fkey, b.label(label), field_type, 1 if required else 0, json.dumps(ch), str(default_value)),
        )
        ctl.audit(db, "Custom field", f"{entity_type}.{fkey} ({field_type})")
        return dict(entity_type=entity_type, field_key=fkey, field_type=field_type, choices=ch)


def set_custom_field_value(path, entity_type, entity_ref, field_key, value):
    fkey = b.key(field_key).replace(" ", "_")
    eref = b.key(entity_ref)
    with b.transaction(path, True) as db:
        row = db.execute(
            "SELECT id, field_type, choices_json FROM custom_fields WHERE entity_type=? AND field_key=? AND active=1",
            (entity_type, fkey),
        ).fetchone()
        if not row:
            raise ValueError(f"Unknown custom field {entity_type}.{fkey}.")
        clean = _validate_field_value(row[1], json.loads(row[2]), value)
        db.execute(
            "INSERT OR REPLACE INTO custom_field_values(field_id, entity_ref, value) VALUES(?,?,?)",
            (row[0], eref, clean),
        )
        return dict(entity_type=entity_type, entity_ref=eref, field_key=fkey, value=clean)


def get_custom_field_values(path, entity_type, entity_ref):
    eref = b.key(entity_ref)
    with b.transaction(path) as db:
        rows = db.execute(
            """SELECT f.field_key, v.value
               FROM custom_field_values v JOIN custom_fields f ON f.id = v.field_id
               WHERE f.entity_type=? AND v.entity_ref=? ORDER BY f.field_key""",
            (entity_type, eref),
        ).fetchall()
        return {r[0]: r[1] for r in rows}


def list_custom_fields(path, entity_type=None):
    with b.transaction(path) as db:
        if entity_type:
            rows = db.execute(
                "SELECT id, entity_type, field_key, label, field_type, required, choices_json, default_value FROM custom_fields WHERE entity_type=? AND active=1 ORDER BY field_key",
                (entity_type,),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT id, entity_type, field_key, label, field_type, required, choices_json, default_value FROM custom_fields WHERE active=1 ORDER BY entity_type, field_key"
            ).fetchall()
        return [
            dict(
                id=r[0], entity_type=r[1], field_key=r[2], label=r[3],
                field_type=r[4], required=bool(r[5]), choices=json.loads(r[6]),
                default_value=r[7],
            )
            for r in rows
        ]


# ---------------------------------------------------------------------------
# Custom Voucher Forms
# ---------------------------------------------------------------------------

def define_voucher_form(path, form_id, name, base_voucher_type, layout, *, validation=None):
    fid = b.key(form_id)
    with b.transaction(path, True, owner=True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT OR REPLACE INTO custom_voucher_forms(
                form_id, name, base_voucher_type, layout_json, validation_json, active, created_by
            ) VALUES(?,?,?,?,?,1,?)""",
            (fid, b.label(name), b.label(base_voucher_type), json.dumps(layout), json.dumps(validation or {}), actor),
        )
        ctl.audit(db, "Custom voucher form", f"{fid} ({base_voucher_type})")
        return dict(form_id=fid, name=b.label(name), base_voucher_type=base_voucher_type)


def list_voucher_forms(path):
    with b.transaction(path) as db:
        rows = db.execute(
            "SELECT form_id, name, base_voucher_type, layout_json, validation_json, active FROM custom_voucher_forms ORDER BY form_id"
        ).fetchall()
        return [
            dict(
                form_id=r[0], name=r[1], base_voucher_type=r[2],
                layout=json.loads(r[3]), validation=json.loads(r[4]), active=bool(r[5]),
            )
            for r in rows
        ]


def post_custom_voucher_form(path, form_id, *, ref, day, memo, lines, custom_values=None):
    fid = b.key(form_id)
    cvals = {b.key(k).replace(" ", "_"): v for k, v in (custom_values or {}).items()}
    rkey = b.key(ref)
    day = b.iso(day)

    with b.transaction(path, True) as db:
        frow = db.execute(
            "SELECT name, base_voucher_type, validation_json FROM custom_voucher_forms WHERE form_id=? AND active=1",
            (fid,),
        ).fetchone()
        if not frow:
            raise ValueError(f"Unknown custom voucher form {form_id!r}.")
        _fname, base_vtype, val_json = frow
        rules = json.loads(val_json)
        if rules.get("require_memo") and not memo.strip():
            raise ValueError("This voucher form requires a narration/memo.")
        max_amt = rules.get("max_amount_paise")
        total_dr = sum(int(v) for _a, v in lines if int(v) > 0)
        if max_amt is not None and total_dr > int(max_amt):
            raise ValueError(f"Voucher total ₹{b.rupees(total_dr)} exceeds form limit ₹{b.rupees(int(max_amt))}.")
        for req_key in rules.get("required_custom_fields", []):
            nk = b.key(req_key).replace(" ", "_")
            if nk not in cvals or str(cvals[nk]).strip() == "":
                raise ValueError(f"Required custom field {nk!r} is missing.")

        # Validate custom field types against schema.
        validated_cf = []
        for fkey, raw_val in cvals.items():
            cf = db.execute(
                "SELECT id, field_type, choices_json FROM custom_fields WHERE entity_type='voucher' AND field_key=? AND active=1",
                (fkey,),
            ).fetchone()
            if not cf:
                raise ValueError(f"Unknown voucher custom field {fkey!r}.")
            clean = _validate_field_value(cf[1], json.loads(cf[2]), raw_val)
            validated_cf.append((cf[0], clean))

        b.valid_date(db, day)
        norm_lines = [(b.resolve_account(db, a, allow_archived=False), int(v)) for a, v in lines]
        seq = b._record(db, rkey, day, memo, norm_lines)
        db.execute("INSERT INTO voucher_kind VALUES(?,?)", (seq, base_vtype))
        for field_id, clean in validated_cf:
            db.execute(
                "INSERT OR REPLACE INTO custom_field_values(field_id, entity_ref, value) VALUES(?,?,?)",
                (field_id, rkey, clean),
            )
        ctl.audit(db, "Custom voucher", f"{fid} · {rkey}")
        return dict(seq=seq, ref=rkey, form_id=fid, custom_fields=cvals)


# ---------------------------------------------------------------------------
# Declarative Report Designer & AST-Safe Formula Evaluator
# ---------------------------------------------------------------------------

def _safe_eval_formula(expr, env):
    """Evaluate arithmetic formulas safely via AST (no function calls, attributes, or eval())."""
    tree = ast.parse(str(expr), mode="eval")

    def _walk(node):
        if isinstance(node, ast.Expression):
            return _walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"Unknown variable {node.id!r} in formula.")
            return float(env[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            val = _walk(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            left = _walk(node.left)
            right = _walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return 0.0 if right == 0 else left / right
        raise ValueError(f"Unsupported expression in formula: {ast.dump(node)}")

    return _walk(tree)


def save_custom_report(path, report_id, name, source, config, *, pinned=False):
    rid = b.key(report_id)
    if source not in REPORT_SOURCES:
        raise ValueError(f"Report source must be one of {REPORT_SOURCES}.")
    with b.transaction(path, True) as db:
        actor = db.execute("SELECT actor()").fetchone()[0]
        db.execute(
            """INSERT OR REPLACE INTO saved_reports(
                report_id, name, source, config_json, pinned, created_by
            ) VALUES(?,?,?,?,?,?)""",
            (rid, b.label(name), source, json.dumps(config or {}), 1 if pinned else 0, actor),
        )
        ctl.audit(db, "Saved report", f"{rid} ({source})")
        return dict(report_id=rid, name=b.label(name), source=source, pinned=bool(pinned))


def toggle_pin_report(path, report_id, pinned):
    rid = b.key(report_id)
    with b.transaction(path, True) as db:
        cur = db.execute(
            "UPDATE saved_reports SET pinned=? WHERE report_id=?", (1 if pinned else 0, rid)
        )
        if not cur.rowcount:
            raise ValueError(f"Unknown saved report {report_id!r}.")
        return dict(report_id=rid, pinned=bool(pinned))


def list_saved_reports(path, *, pinned_only=False):
    with b.transaction(path) as db:
        sql = "SELECT report_id, name, source, config_json, pinned, created_by FROM saved_reports"
        if pinned_only:
            sql += " WHERE pinned=1"
        sql += " ORDER BY pinned DESC, name"
        return [
            dict(
                report_id=r[0], name=r[1], source=r[2],
                config=json.loads(r[3]), pinned=bool(r[4]), created_by=r[5],
            )
            for r in db.execute(sql).fetchall()
        ]


def run_custom_report(path, report_id, *, start="2000-01-01", end="9999-12-31"):
    rid = b.key(report_id)
    with b.transaction(path) as db:
        meta = db.execute(
            "SELECT name, source, config_json FROM saved_reports WHERE report_id=?", (rid,)
        ).fetchone()
        if not meta:
            raise ValueError(f"Unknown saved report {report_id!r}.")
        name, source, cjson = meta
        cfg = json.loads(cjson)
        filters = cfg.get("filters", {})
        formulas = cfg.get("formulas", {})

        records = []
        if source == "journal":
            for seq, ref, day, vtype, memo, raw in db.execute(
                """SELECT j.seq, j.ref, j.day, COALESCE(k.kind, 'Journal'), j.memo, j.lines
                   FROM journal j LEFT JOIN voucher_kind k ON k.seq = j.seq
                   WHERE j.day BETWEEN ? AND ? ORDER BY j.day, j.seq""",
                (start, end),
            ).fetchall():
                if filters.get("vtype") and vtype != filters["vtype"]:
                    continue
                for acct, amt in json.loads(raw):
                    if filters.get("account") and acct != b.key(filters["account"]):
                        continue
                    debit = amt if amt > 0 else 0
                    credit = -amt if amt < 0 else 0
                    abs_amt = abs(amt)
                    if filters.get("min_amount_paise") is not None and abs_amt < int(filters["min_amount_paise"]):
                        continue
                    if filters.get("max_amount_paise") is not None and abs_amt > int(filters["max_amount_paise"]):
                        continue
                    rec = dict(
                        seq=seq, ref=ref, day=day, vtype=vtype, memo=memo,
                        account=acct, debit_paise=debit, credit_paise=credit, amount_paise=abs_amt,
                    )
                    for fname, fexpr in formulas.items():
                        rec[fname] = _safe_eval_formula(fexpr, {"debit": debit, "credit": credit, "amount": abs_amt})
                    records.append(rec)
        elif source == "ledgers":
            for code, lname, cat, grp in db.execute(
                "SELECT a.code, a.name, a.category, COALESCE(m.group_name,'') FROM accounts a LEFT JOIN membership m ON m.code=a.code ORDER BY a.code"
            ).fetchall():
                if filters.get("group") and grp != filters["group"]:
                    continue
                records.append(dict(code=code, name=lname, category=cat, group=grp))
        else:
            for (code, _seq), (lname, grp, ref, dt, side, open_p) in ctl.outstanding(db, end).items():
                if filters.get("group") and grp != filters["group"]:
                    continue
                rec = dict(account=code, name=lname, group=grp, ref=ref, day=dt, side=side, open_paise=open_p)
                for fname, fexpr in formulas.items():
                    rec[fname] = _safe_eval_formula(fexpr, {"open": open_p})
                records.append(rec)

        sort_by = cfg.get("sort_by")
        if sort_by and records and sort_by in records[0]:
            records.sort(key=lambda r: r.get(sort_by))

        group_by = cfg.get("group_by")
        if group_by and records and group_by in records[0]:
            grouped = defaultdict(int)
            for r in records:
                val = r.get("amount_paise", r.get("open_paise", 1))
                grouped[r[group_by]] += val
            records = [{group_by: k, "total": v} for k, v in sorted(grouped.items())]

        cols = list(records[0].keys()) if records else []
        return dict(report_id=rid, name=name, source=source, columns=cols, rows=records, count=len(records))


# ---------------------------------------------------------------------------
# TDL Migration Analyzer
# ---------------------------------------------------------------------------

def analyze_tdl_snippet(tdl_text):
    """Parse common TDL definition headers and map them to Lakeside declarative equivalents."""
    udfs = re.findall(r"\[System\s*:\s*UDF\]", tdl_text, flags=re.I)
    udf_names = re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(String|Number|Date|Amount|Logical)", tdl_text, flags=re.M | re.I)
    reports = re.findall(r"\[#?Report\s*:\s*([^\]]+)\]", tdl_text, flags=re.I)
    forms = re.findall(r"\[#?Form\s*:\s*([^\]]+)\]", tdl_text, flags=re.I)
    fields = re.findall(r"\[#?Field\s*:\s*([^\]]+)\]", tdl_text, flags=re.I)

    mapping = []
    for uname, utype in udf_names:
        mapped_type = {
            "string": "text", "number": "number", "date": "date",
            "amount": "money", "logical": "bool",
        }.get(utype.lower(), "text")
        mapping.append(dict(tdl=f"UDF {uname}:{utype}", lakeside=f"define_custom_field(entity, '{uname.lower()}', ..., '{mapped_type}')"))
    for rep in reports:
        mapping.append(dict(tdl=f"Report:{rep.strip()}", lakeside=f"save_custom_report('{rep.strip().lower()}', ...)"))
    for frm in forms:
        mapping.append(dict(tdl=f"Form:{frm.strip()}", lakeside=f"define_voucher_form('{frm.strip().lower()}', ...)"))

    return dict(
        udf_sections=len(udfs),
        udfs=[dict(name=n, type=t) for n, t in udf_names],
        reports=[r.strip() for r in reports],
        forms=[f.strip() for f in forms],
        fields=[f.strip() for f in fields],
        lakeside_mapping=mapping,
        notice="Raw TDL/TCP binaries are never executed in Lakeside. Port definitions using the declarative API above.",
    )
