"""Employee profiles, groups, shifts, leave, attendance & effective-dated salary revisions. No Tally imports."""

from collections import defaultdict
from datetime import date, timedelta
import json

import books as b
import controls as ctl
import inventory as inv
import operations as op
import payroll_compliance as pc

ATTENDANCE_STATUSES = (
    "Present",
    "Half day",
    "Paid leave",
    "Unpaid leave",
    "Absent",
    "Weekly off",
    "Holiday",
    "Production",
)

_EMP_COLS = (
    "id",
    "emp_code",
    "name",
    "group_name",
    "designation",
    "join_date",
    "exit_date",
    "state_code",
    "pan",
    "uan",
    "esic_no",
    "bank_account",
    "ifsc",
    "tax_regime",
    "pf_applicable",
    "esi_applicable",
    "pt_applicable",
    "status",
    "created_utc",
)


def _fy_for(iso_day):
    d = date.fromisoformat(b.iso(iso_day))
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[-2:]}"


def _emp_row(db, emp_code):
    code = b.key(emp_code).upper()
    row = db.execute(
        f"SELECT {', '.join(_EMP_COLS)} FROM employees WHERE emp_code=?",
        (code,),
    ).fetchone()
    if not row:
        raise ValueError(f"Unknown employee {emp_code!r}.")
    return dict(zip(_EMP_COLS, row))


def add_group(path, name, *, department="", cost_centre=""):
    clean_name = b.label(name)
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        db.execute(
            "INSERT OR REPLACE INTO employee_groups(name, department, cost_centre, active) VALUES(?,?,?,1)",
            (clean_name, department.strip(), cost_centre.strip()),
        )
        ctl.audit(db, "Employee group", clean_name)
        return dict(name=clean_name, department=department.strip(), cost_centre=cost_centre.strip())


def list_groups(path):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        rows = db.execute(
            "SELECT name, department, cost_centre, active FROM employee_groups ORDER BY name"
        ).fetchall()
        return [
            dict(name=r[0], department=r[1], cost_centre=r[2], active=bool(r[3]))
            for r in rows
        ]


def add_shift(
    path,
    name,
    start_time,
    end_time,
    work_hours="8",
    *,
    grace_mins=0,
    overtime_mult="1.5",
):
    clean_name = b.label(name)
    wh_milli = inv.qty_milli(str(work_hours), zero=False)
    ot_mult_milli = inv.qty_milli(str(overtime_mult), zero=False)
    ot_mult_bps = ot_mult_milli * 10
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        db.execute(
            """INSERT OR REPLACE INTO shifts(
                name, start_time, end_time, work_hours_milli, grace_mins, overtime_mult_bps
            ) VALUES(?,?,?,?,?,?)""",
            (clean_name, start_time.strip(), end_time.strip(), wh_milli, int(grace_mins), ot_mult_bps),
        )
        ctl.audit(db, "Shift", f"{clean_name} · {start_time}-{end_time}")
        return dict(name=clean_name, work_hours_milli=wh_milli, overtime_mult_bps=ot_mult_bps)


def list_shifts(path):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        rows = db.execute(
            "SELECT name, start_time, end_time, work_hours_milli, grace_mins, overtime_mult_bps FROM shifts ORDER BY name"
        ).fetchall()
        return [
            dict(
                name=r[0],
                start_time=r[1],
                end_time=r[2],
                work_hours_milli=r[3],
                grace_mins=r[4],
                overtime_mult_bps=r[5],
            )
            for r in rows
        ]


def add_employee(
    path,
    emp_code,
    name,
    join_date,
    *,
    group_name="General",
    designation="",
    state_code="27",
    pan="",
    uan="",
    esic_no="",
    bank_account="",
    ifsc="",
    tax_regime="New",
    pf_applicable=True,
    esi_applicable=True,
    pt_applicable=True,
):
    code = b.key(emp_code).upper()
    clean_name = b.label(name)
    jdate = b.iso(join_date)
    regime = tax_regime.strip().title()
    if regime not in ("New", "Old"):
        raise ValueError("tax_regime must be 'New' or 'Old'.")
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        if db.execute("SELECT 1 FROM employees WHERE emp_code=?", (code,)).fetchone():
            raise ValueError(f"Employee {code} already exists.")
        db.execute(
            "INSERT OR IGNORE INTO employee_groups(name, department, cost_centre, active) VALUES(?, '', '', 1)",
            (group_name.strip() or "General",),
        )
        cur = db.execute(
            """INSERT INTO employees(
                emp_code, name, group_name, designation, join_date, exit_date,
                state_code, pan, uan, esic_no, bank_account, ifsc, tax_regime,
                pf_applicable, esi_applicable, pt_applicable, status
            ) VALUES(?,?,?,?,?,'',?,?,?,?,?,?,?,?,?,?,'Active')""",
            (
                code,
                clean_name,
                group_name.strip() or "General",
                designation.strip(),
                jdate,
                state_code.strip().upper() or "27",
                pan.strip().upper(),
                uan.strip(),
                esic_no.strip(),
                bank_account.strip(),
                ifsc.strip().upper(),
                regime,
                1 if pf_applicable else 0,
                1 if esi_applicable else 0,
                1 if pt_applicable else 0,
            ),
        )
        ctl.audit(db, "Employee added", f"{code} · {clean_name}")
        return dict(id=cur.lastrowid, emp_code=code, name=clean_name, join_date=jdate)


def update_employee(path, emp_code, **fields):
    allowed = {
        "name",
        "group_name",
        "designation",
        "exit_date",
        "state_code",
        "pan",
        "uan",
        "esic_no",
        "bank_account",
        "ifsc",
        "tax_regime",
        "pf_applicable",
        "esi_applicable",
        "pt_applicable",
        "status",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        raise ValueError("No valid employee fields provided to update.")
    if "exit_date" in updates and updates["exit_date"]:
        updates["exit_date"] = b.iso(updates["exit_date"])
    if "tax_regime" in updates:
        r = str(updates["tax_regime"]).strip().title()
        if r not in ("New", "Old"):
            raise ValueError("tax_regime must be 'New' or 'Old'.")
        updates["tax_regime"] = r
    for flag in ("pf_applicable", "esi_applicable", "pt_applicable"):
        if flag in updates:
            updates[flag] = 1 if updates[flag] else 0
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        emp = _emp_row(db, emp_code)
        cols = ", ".join(f"{k}=?" for k in updates)
        db.execute(
            f"UPDATE employees SET {cols} WHERE id=?",
            (*updates.values(), emp["id"]),
        )
        ctl.audit(db, "Employee updated", f"{emp['emp_code']} · {', '.join(sorted(updates))}")
        return _emp_row(db, emp_code)


def list_employees(path, *, active_only=False):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        sql = f"SELECT {', '.join(_EMP_COLS)} FROM employees"
        if active_only:
            sql += " WHERE status='Active'"
        sql += " ORDER BY emp_code"
        return [dict(zip(_EMP_COLS, r)) for r in db.execute(sql).fetchall()]


def get_employee(path, emp_code):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        return _emp_row(db, emp_code)


def add_salary_revision(
    path,
    emp_code,
    effective_from,
    basic,
    *,
    hra="0",
    allowances=None,
    piece_rate="0",
    overtime_hourly="0",
    reason="",
):
    eff = b.iso(effective_from)
    basic_p = op.money(str(basic), "Basic INR", zero=False)
    hra_p = op.money(str(hra or "0"), "HRA INR", zero=True)
    piece_p = op.money(str(piece_rate or "0"), "Piece rate INR", zero=True)
    ot_p = op.money(str(overtime_hourly or "0"), "Overtime hourly INR", zero=True)
    allow_map = {}
    if allowances:
        for k, v in allowances.items():
            allow_map[b.label(k)] = op.money(str(v or "0"), f"{k} INR", zero=True)
    with b.transaction(path, True) as db:
        actor, _ = pc.authorize_payroll(db, "Processor")
        emp = _emp_row(db, emp_code)
        db.execute(
            """INSERT OR REPLACE INTO salary_structures(
                emp_id, effective_from, basic_paise, hra_paise, allowances_json,
                piece_rate_paise, overtime_hourly_paise, reason, created_by
            ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                emp["id"],
                eff,
                basic_p,
                hra_p,
                json.dumps(allow_map),
                piece_p,
                ot_p,
                reason.strip(),
                actor,
            ),
        )
        ctl.audit(
            db,
            "Salary revision",
            f"{emp['emp_code']} · from {eff} · basic ₹{b.rupees(basic_p)}",
        )
        return dict(
            emp_code=emp["emp_code"],
            effective_from=eff,
            basic_paise=basic_p,
            hra_paise=hra_p,
            allowances=allow_map,
        )


def salary_history(path, emp_code):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        emp = _emp_row(db, emp_code)
        rows = db.execute(
            """SELECT effective_from, basic_paise, hra_paise, allowances_json,
                      piece_rate_paise, overtime_hourly_paise, reason, created_by
               FROM salary_structures WHERE emp_id=? ORDER BY effective_from""",
            (emp["id"],),
        ).fetchall()
        return [
            dict(
                effective_from=r[0],
                basic_paise=r[1],
                hra_paise=r[2],
                allowances=json.loads(r[3]),
                piece_rate_paise=r[4],
                overtime_hourly_paise=r[5],
                reason=r[6],
                created_by=r[7],
            )
            for r in rows
        ]


def set_leave_balance(path, emp_code, leave_type, fy, opening_days, *, accrued_days="0"):
    ltype = b.label(leave_type)
    open_m = inv.qty_milli(str(opening_days), zero=True)
    acc_m = inv.qty_milli(str(accrued_days or "0"), zero=True)
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        emp = _emp_row(db, emp_code)
        cur = db.execute(
            "SELECT used_milli FROM leave_balances WHERE emp_id=? AND leave_type=? AND fy=?",
            (emp["id"], ltype, fy.strip()),
        ).fetchone()
        used_m = cur[0] if cur else 0
        db.execute(
            """INSERT OR REPLACE INTO leave_balances(
                emp_id, leave_type, fy, opening_milli, accrued_milli, used_milli
            ) VALUES(?,?,?,?,?,?)""",
            (emp["id"], ltype, fy.strip(), open_m, acc_m, used_m),
        )
        ctl.audit(db, "Leave balance", f"{emp['emp_code']} · {ltype} · {fy}")
        return dict(emp_code=emp["emp_code"], leave_type=ltype, fy=fy.strip(), available_milli=open_m + acc_m - used_m)


def get_leave_balances(path, emp_code, fy=None):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        emp = _emp_row(db, emp_code)
        if fy:
            rows = db.execute(
                "SELECT leave_type, fy, opening_milli, accrued_milli, used_milli FROM leave_balances WHERE emp_id=? AND fy=? ORDER BY leave_type",
                (emp["id"], fy.strip()),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT leave_type, fy, opening_milli, accrued_milli, used_milli FROM leave_balances WHERE emp_id=? ORDER BY fy, leave_type",
                (emp["id"],),
            ).fetchall()
        return [
            dict(
                leave_type=r[0],
                fy=r[1],
                opening_milli=r[2],
                accrued_milli=r[3],
                used_milli=r[4],
                balance_milli=r[2] + r[3] - r[4],
            )
            for r in rows
        ]


def _write_attendance_row(db, emp, day, status, shift_name, hours, overtime_hours, units_produced, leave_type, note):
    if status not in ATTENDANCE_STATUSES:
        raise ValueError(f"Attendance status must be one of {', '.join(ATTENDANCE_STATUSES)}.")
    day = b.iso(day)
    if day < emp["join_date"]:
        raise ValueError(f"Attendance date {day} precedes join date {emp['join_date']}.")
    hours_m = inv.qty_milli(str(hours or "0"), zero=True)
    ot_m = inv.qty_milli(str(overtime_hours or "0"), zero=True)
    units_m = inv.qty_milli(str(units_produced or "0"), zero=True)

    prev = db.execute(
        "SELECT status, note FROM attendance WHERE emp_id=? AND day=?",
        (emp["id"], day),
    ).fetchone()
    if status == "Paid leave" and leave_type and (not prev or prev[0] != "Paid leave"):
        fy = _fy_for(day)
        lb_row = db.execute(
            "SELECT opening_milli, accrued_milli, used_milli FROM leave_balances WHERE emp_id=? AND leave_type=? AND fy=?",
            (emp["id"], b.label(leave_type), fy),
        ).fetchone()
        if not lb_row:
            raise ValueError(f"No {leave_type} balance configured for {emp['emp_code']} in FY {fy}.")
        avail = lb_row[0] + lb_row[1] - lb_row[2]
        if avail < inv.SCALE:
            raise ValueError(
                f"Insufficient {leave_type} balance for {emp['emp_code']} (available: {inv.format_milli(avail)} days)."
            )
        db.execute(
            "UPDATE leave_balances SET used_milli = used_milli + ? WHERE emp_id=? AND leave_type=? AND fy=?",
            (inv.SCALE, emp["id"], b.label(leave_type), fy),
        )

    db.execute(
        """INSERT OR REPLACE INTO attendance(
            emp_id, day, status, shift_name, hours_milli, overtime_milli, units_produced_milli, note
        ) VALUES(?,?,?,?,?,?,?,?)""",
        (emp["id"], day, status, shift_name.strip(), hours_m, ot_m, units_m, note.strip()),
    )


def record_attendance(
    path,
    emp_code,
    day,
    status,
    *,
    shift_name="",
    hours="8",
    overtime_hours="0",
    units_produced="0",
    leave_type="",
    note="",
):
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        emp = _emp_row(db, emp_code)
        _write_attendance_row(
            db, emp, day, status, shift_name, hours, overtime_hours, units_produced, leave_type, note
        )
        return dict(emp_code=emp["emp_code"], day=b.iso(day), status=status)


def record_attendance_bulk(path, entries):
    """Record multiple attendance rows in one atomic transaction."""
    with b.transaction(path, True) as db:
        pc.authorize_payroll(db, "Processor")
        count = 0
        for e in entries:
            emp = _emp_row(db, e["emp_code"])
            _write_attendance_row(
                db,
                emp,
                e["day"],
                e["status"],
                e.get("shift_name", ""),
                e.get("hours", "8"),
                e.get("overtime_hours", "0"),
                e.get("units_produced", "0"),
                e.get("leave_type", ""),
                e.get("note", ""),
            )
            count += 1
        return count


def list_attendance(path, emp_code=None, *, start=None, end=None):
    with b.transaction(path) as db:
        pc.authorize_payroll(db, "Viewer")
        where = []
        params = []
        if emp_code:
            emp = _emp_row(db, emp_code)
            where.append("a.emp_id=?")
            params.append(emp["id"])
        if start:
            where.append("a.day>=?")
            params.append(b.iso(start))
        if end:
            where.append("a.day<=?")
            params.append(b.iso(end))
        sql = """SELECT e.emp_code, e.name, a.day, a.status, a.shift_name,
                        a.hours_milli, a.overtime_milli, a.units_produced_milli, a.note
                 FROM attendance a JOIN employees e ON e.id = a.emp_id"""
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY a.day, e.emp_code"
        return [
            dict(
                emp_code=r[0],
                name=r[1],
                day=r[2],
                status=r[3],
                shift_name=r[4],
                hours_milli=r[5],
                overtime_milli=r[6],
                units_produced_milli=r[7],
                note=r[8],
            )
            for r in db.execute(sql, params).fetchall()
        ]


def calculate_period_earnings(db, emp_row, period_start, period_end):
    """Prorate salary across mid-month join/exit, salary revisions, LOP, OT, and production units."""
    p_start = date.fromisoformat(b.iso(period_start))
    p_end = date.fromisoformat(b.iso(period_end))
    if p_end < p_start:
        raise ValueError("period_end must be on or after period_start.")
    total_days = (p_end - p_start).days + 1
    total_days_milli = total_days * inv.SCALE

    join_d = date.fromisoformat(emp_row["join_date"])
    exit_d = date.fromisoformat(emp_row["exit_date"]) if emp_row["exit_date"] else p_end
    eff_start = max(p_start, join_d)
    eff_end = min(p_end, exit_d)
    if eff_end < eff_start:
        return None

    structures = db.execute(
        """SELECT effective_from, basic_paise, hra_paise, allowances_json,
                  piece_rate_paise, overtime_hourly_paise
           FROM salary_structures WHERE emp_id=? AND effective_from <= ?
           ORDER BY effective_from ASC""",
        (emp_row["id"], period_end),
    ).fetchall()
    if not structures:
        raise ValueError(
            f"No salary structure effective on or before {period_end} for {emp_row['emp_code']}."
        )

    att_rows = {
        r[0]: dict(
            status=r[1],
            shift_name=r[2],
            hours_milli=r[3],
            overtime_milli=r[4],
            units_produced_milli=r[5],
        )
        for r in db.execute(
            """SELECT day, status, shift_name, hours_milli, overtime_milli, units_produced_milli
               FROM attendance WHERE emp_id=? AND day BETWEEN ? AND ?""",
            (emp_row["id"], period_start, period_end),
        ).fetchall()
    }
    shifts_map = {
        r[0]: (r[1], r[2])
        for r in db.execute("SELECT name, work_hours_milli, overtime_mult_bps FROM shifts").fetchall()
    }

    seg_data = defaultdict(
        lambda: dict(paid_milli=0, lop_milli=0, ot_milli=0, units_milli=0, ot_fallback_paise=0)
    )
    paid_days_milli = 0
    lop_days_milli = 0

    cur = eff_start
    while cur <= eff_end:
        d_iso = cur.isoformat()
        active_idx = None
        for idx, s in enumerate(structures):
            if s[0] <= d_iso:
                active_idx = idx
            else:
                break
        if active_idx is None:
            cur += timedelta(days=1)
            continue

        s_eff, basic_p, hra_p, _ajson, piece_p, ot_hr_p = structures[active_idx]
        att = att_rows.get(d_iso)
        if att is None:
            day_paid_m, day_lop_m = inv.SCALE, 0
            day_ot_m, day_units_m = 0, 0
            sh_name = "General"
        else:
            st = att["status"]
            if st in ("Unpaid leave", "Absent"):
                day_paid_m, day_lop_m = 0, inv.SCALE
            elif st == "Half day":
                day_paid_m, day_lop_m = inv.SCALE // 2, inv.SCALE // 2
            else:
                day_paid_m, day_lop_m = inv.SCALE, 0
            day_ot_m = att["overtime_milli"]
            day_units_m = att["units_produced_milli"]
            sh_name = att["shift_name"] or "General"

        seg = seg_data[active_idx]
        seg["paid_milli"] += day_paid_m
        seg["lop_milli"] += day_lop_m
        seg["ot_milli"] += day_ot_m
        seg["units_milli"] += day_units_m
        if day_ot_m and ot_hr_p == 0:
            wh_m, ot_mult_bps = shifts_map.get(sh_name, (8000, 15000))
            denom_m = max(1, total_days * wh_m)
            # hourly = basic / (total_days * shift_hours) * (ot_mult_bps / 10000)
            ot_val = (basic_p * day_ot_m * ot_mult_bps + (denom_m * 10000) // 2) // (
                denom_m * 10000
            )
            seg["ot_fallback_paise"] += ot_val
        paid_days_milli += day_paid_m
        lop_days_milli += day_lop_m
        cur += timedelta(days=1)

    total_basic = 0
    total_hra = 0
    total_allow = defaultdict(int)
    total_ot = 0
    total_prod = 0
    segments_out = []

    for idx in sorted(seg_data):
        seg = seg_data[idx]
        s_eff, basic_p, hra_p, ajson, piece_p, ot_hr_p = structures[idx]
        amap = json.loads(ajson)
        pm = seg["paid_milli"]
        s_basic = (basic_p * pm + total_days_milli // 2) // total_days_milli
        s_hra = (hra_p * pm + total_days_milli // 2) // total_days_milli
        s_allow = {}
        for k, v in amap.items():
            val = (int(v) * pm + total_days_milli // 2) // total_days_milli
            s_allow[k] = val
            total_allow[k] += val
        if ot_hr_p > 0:
            s_ot = (ot_hr_p * seg["ot_milli"] + inv.SCALE // 2) // inv.SCALE
        else:
            s_ot = seg["ot_fallback_paise"]
        s_prod = (piece_p * seg["units_milli"] + inv.SCALE // 2) // inv.SCALE
        total_basic += s_basic
        total_hra += s_hra
        total_ot += s_ot
        total_prod += s_prod
        segments_out.append(
            dict(
                effective_from=s_eff,
                paid_days_milli=pm,
                lop_days_milli=seg["lop_milli"],
                basic_paise=s_basic,
                hra_paise=s_hra,
                allowances=s_allow,
                overtime_paise=s_ot,
                production_paise=s_prod,
            )
        )

    other_earnings = sum(total_allow.values())
    return dict(
        paid_days_milli=paid_days_milli,
        lop_days_milli=lop_days_milli,
        total_days_milli=total_days_milli,
        basic_paise=total_basic,
        hra_paise=total_hra,
        allowances=dict(total_allow),
        other_earnings_paise=other_earnings,
        overtime_paise=total_ot,
        production_paise=total_prod,
        segments=segments_out,
    )
