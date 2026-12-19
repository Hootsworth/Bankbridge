"""Payroll compliance (PF, ESI, PT, TDS), period/state rules, and independent access. No Tally imports."""

from collections import defaultdict
import csv
import io
import json

import books as b
import controls as ctl

PAYROLL_LEVELS = ("Admin", "Processor", "Viewer", "None")
_LEVEL_RANK = {"None": 0, "Viewer": 1, "Processor": 2, "Admin": 3}

DISCLAIMER = (
    "Offline working paper only. Verify rates, exemptions and statutory formats "
    "against current EPFO, ESIC, state PT and Income Tax utilities before filing."
)


def _round_rupee(paise):
    """Round paise to nearest rupee (half-up)."""
    return ((paise + 50) // 100) * 100


def _ceil_rupee(paise):
    """Round paise UP to next whole rupee."""
    return ((paise + 99) // 100) * 100


def authorize_payroll(db, required="Viewer"):
    """Enforce independent payroll access distinct from general Books ledger role."""
    if required not in _LEVEL_RANK:
        raise ValueError(f"Unknown payroll access level: {required!r}.")
    if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return ("Local owner", "Admin")
    actor = db.execute("SELECT actor()").fetchone()[0]
    role = db.execute("SELECT role()").fetchone()[0]
    row = db.execute(
        "SELECT level FROM payroll_access WHERE user_name=?",
        (actor,),
    ).fetchone()
    if row is not None:
        level = row[0]
    elif role == "Owner":
        level = "Admin"
    else:
        level = "None"
    if _LEVEL_RANK.get(level, 0) < _LEVEL_RANK[required]:
        raise PermissionError(
            f"Payroll access ({required}) is restricted for {actor} (current level: {level}). "
            "Ask an Owner or Payroll Admin to grant access."
        )
    return (actor, level)


def set_payroll_access(path, user_name, level):
    """Grant or revoke independent payroll access for an existing Books user."""
    if level not in PAYROLL_LEVELS:
        raise ValueError(f"Payroll access level must be one of {', '.join(PAYROLL_LEVELS)}.")
    target = b.key(user_name)
    with b.transaction(path, True, owner=True) as db:
        actor, _ = authorize_payroll(db, "Admin")
        user_row = db.execute(
            "SELECT role FROM users WHERE name=?", (target,)
        ).fetchone()
        if not user_row:
            raise ValueError(f"No user named {user_name!r}. Create the user under Company access first.")
        if level != "Admin":
            # Count remaining effective Admins.
            admins = 0
            for uname, urole in db.execute(
                "SELECT name, role FROM users WHERE role != 'Disabled'"
            ).fetchall():
                if uname == target:
                    continue
                prow = db.execute(
                    "SELECT level FROM payroll_access WHERE user_name=?", (uname,)
                ).fetchone()
                eff = prow[0] if prow else ("Admin" if urole == "Owner" else "None")
                if eff == "Admin":
                    admins += 1
            if admins == 0:
                raise ValueError("Cannot remove Payroll Admin from the last remaining Admin.")
        db.execute(
            "INSERT OR REPLACE INTO payroll_access(user_name, level, granted_by) VALUES(?,?,?)",
            (target, level, actor),
        )
        ctl.audit(db, "Payroll access", f"{target} · {level}")
        return dict(user_name=target, level=level, granted_by=actor)


def list_payroll_access(path):
    with b.transaction(path) as db:
        authorize_payroll(db, "Viewer")
        users = db.execute(
            "SELECT name, role FROM users ORDER BY name"
        ).fetchall()
        explicit = dict(
            db.execute("SELECT user_name, level FROM payroll_access").fetchall()
        )
        out = []
        if not users:
            return [dict(user_name="Local owner", books_role="Owner", payroll_level="Admin", source="Default")]
        for uname, urole in users:
            if uname in explicit:
                out.append(dict(user_name=uname, books_role=urole, payroll_level=explicit[uname], source="Explicit"))
            else:
                eff = "Admin" if urole == "Owner" else "None"
                out.append(dict(user_name=uname, books_role=urole, payroll_level=eff, source="Default"))
        return out


DEFAULT_RULES = (
    (
        "PF",
        "",
        "2024-04-01",
        "",
        dict(
            emp_bps=1200,
            er_epf_bps=367,
            er_eps_bps=833,
            wage_cap_paise=1500000,
            eps_cap_paise=125000,
            round_rupee=True,
        ),
        "EPF & EPS default statutory baseline (₹15,000 wage cap)",
    ),
    (
        "ESI",
        "",
        "2024-04-01",
        "",
        dict(
            wage_ceiling_paise=2100000,
            emp_bps=75,
            er_bps=325,
            ceil_rupee=True,
        ),
        "ESIC default statutory baseline (₹21,000 gross ceiling)",
    ),
    (
        "PT",
        "27",
        "2024-04-01",
        "",
        dict(
            slabs=[
                dict(max_paise=750000, tax_paise=0),
                dict(max_paise=1000000, tax_paise=17500),
                dict(max_paise=None, tax_paise=20000),
            ],
            feb_override_paise=30000,
        ),
        "Maharashtra PT (₹200/mo, ₹300 in February)",
    ),
    (
        "PT",
        "29",
        "2024-04-01",
        "",
        dict(
            slabs=[
                dict(max_paise=2499999, tax_paise=0),
                dict(max_paise=None, tax_paise=20000),
            ],
            feb_override_paise=None,
        ),
        "Karnataka PT (₹200/mo at ₹25,000+)",
    ),
    (
        "PT",
        "24",
        "2024-04-01",
        "",
        dict(
            slabs=[
                dict(max_paise=1199999, tax_paise=0),
                dict(max_paise=None, tax_paise=20000),
            ],
            feb_override_paise=None,
        ),
        "Gujarat PT (₹200/mo at ₹12,000+)",
    ),
    (
        "PT",
        "33",
        "2024-04-01",
        "",
        dict(
            slabs=[
                dict(max_paise=350000, tax_paise=0),
                dict(max_paise=500000, tax_paise=2250),
                dict(max_paise=750000, tax_paise=5250),
                dict(max_paise=1000000, tax_paise=11500),
                dict(max_paise=1250000, tax_paise=17000),
                dict(max_paise=None, tax_paise=20833),
            ],
            feb_override_paise=None,
        ),
        "Tamil Nadu PT (monthly equivalent of half-yearly slabs)",
    ),
    (
        "PT",
        "07",
        "2024-04-01",
        "",
        dict(
            slabs=[dict(max_paise=None, tax_paise=0)],
            feb_override_paise=None,
        ),
        "Delhi (no Professional Tax)",
    ),
    (
        "TDS",
        "NEW",
        "2024-04-01",
        "2025-03-31",
        dict(
            std_deduction_paise=7500000,
            slabs=[
                dict(max_paise=30000000, rate_bps=0),
                dict(max_paise=70000000, rate_bps=500),
                dict(max_paise=100000000, rate_bps=1000),
                dict(max_paise=120000000, rate_bps=1500),
                dict(max_paise=150000000, rate_bps=2000),
                dict(max_paise=None, rate_bps=3000),
            ],
            rebate_limit_paise=70000000,
            cess_bps=400,
        ),
        "FY 2024-25 New Regime (Sec 115BAC)",
    ),
    (
        "TDS",
        "NEW",
        "2025-04-01",
        "",
        dict(
            std_deduction_paise=7500000,
            slabs=[
                dict(max_paise=40000000, rate_bps=0),
                dict(max_paise=80000000, rate_bps=500),
                dict(max_paise=120000000, rate_bps=1000),
                dict(max_paise=160000000, rate_bps=1500),
                dict(max_paise=200000000, rate_bps=2000),
                dict(max_paise=240000000, rate_bps=2500),
                dict(max_paise=None, rate_bps=3000),
            ],
            rebate_limit_paise=120000000,
            cess_bps=400,
        ),
        "FY 2025-26 New Regime (Sec 115BAC)",
    ),
    (
        "TDS",
        "OLD",
        "2024-04-01",
        "",
        dict(
            std_deduction_paise=5000000,
            slabs=[
                dict(max_paise=25000000, rate_bps=0),
                dict(max_paise=50000000, rate_bps=500),
                dict(max_paise=100000000, rate_bps=2000),
                dict(max_paise=None, rate_bps=3000),
            ],
            rebate_limit_paise=50000000,
            cess_bps=400,
        ),
        "Old Tax Regime baseline",
    ),
)


def seed_default_rules(db):
    for rtype, state, eff_from, eff_to, cfg, note in DEFAULT_RULES:
        db.execute(
            """INSERT OR IGNORE INTO payroll_statutory_rules(
                rule_type, state_code, effective_from, effective_to, config_json, source_note
            ) VALUES(?,?,?,?,?,?)""",
            (rtype, state, eff_from, eff_to, json.dumps(cfg), note),
        )


def set_statutory_rule(
    path,
    rule_type,
    state_code,
    effective_from,
    config,
    *,
    effective_to="",
    source_note="",
):
    """Add or update a period/state statutory rule (Payroll Admin only)."""
    rtype = rule_type.strip().upper()
    if rtype not in ("PF", "ESI", "PT", "TDS"):
        raise ValueError("rule_type must be PF, ESI, PT or TDS.")
    sc = state_code.strip().upper()
    eff_from = b.iso(effective_from)
    eff_to = b.iso(effective_to) if effective_to else ""
    if eff_to and eff_to < eff_from:
        raise ValueError("effective_to must be on or after effective_from.")
    with b.transaction(path, True, owner=True) as db:
        authorize_payroll(db, "Admin")
        db.execute(
            """INSERT OR REPLACE INTO payroll_statutory_rules(
                rule_type, state_code, effective_from, effective_to, config_json, source_note
            ) VALUES(?,?,?,?,?,?)""",
            (rtype, sc, eff_from, eff_to, json.dumps(config), source_note.strip()),
        )
        ctl.audit(db, "Statutory rule", f"{rtype} · {sc or 'ALL'} · from {eff_from}")
        return dict(rule_type=rtype, state_code=sc, effective_from=eff_from)


def get_rule(db, rule_type, state_code, as_of_date):
    """Lookup the active statutory rule for a type, state/regime, and date."""
    as_of = b.iso(as_of_date)
    rtype = rule_type.strip().upper()
    sc = (state_code or "").strip().upper()
    row = db.execute(
        """SELECT config_json, effective_from, effective_to, source_note
           FROM payroll_statutory_rules
           WHERE rule_type=? AND state_code=?
             AND effective_from <= ?
             AND (effective_to = '' OR effective_to >= ?)
           ORDER BY effective_from DESC LIMIT 1""",
        (rtype, sc, as_of, as_of),
    ).fetchone()
    if not row:
        return None
    return dict(
        config=json.loads(row[0]),
        effective_from=row[1],
        effective_to=row[2],
        source_note=row[3],
    )


def calc_pf(db, pf_wage_paise, as_of_date, *, applicable=True):
    if not applicable or pf_wage_paise <= 0:
        return dict(emp_pf=0, er_epf=0, er_eps=0, er_total=0, pf_base=0, eps_base=0)
    rule = get_rule(db, "PF", "", as_of_date)
    if not rule:
        raise ValueError(f"No PF statutory rule active on {as_of_date}.")
    cfg = rule["config"]
    cap = int(cfg["wage_cap_paise"])
    pf_base = min(pf_base_raw := int(pf_wage_paise), cap) if cap else int(pf_wage_paise)
    emp_pf = (pf_base * int(cfg["emp_bps"]) + 5000) // 10000
    er_eps = (pf_base * int(cfg["er_eps_bps"]) + 5000) // 10000
    er_eps_cap = int(cfg.get("eps_cap_paise", 0))
    if er_eps_cap:
        er_eps = min(er_eps, er_eps_cap)
    er_total_raw = (pf_base * (int(cfg["er_epf_bps"]) + int(cfg["er_eps_bps"])) + 5000) // 10000
    if cfg.get("round_rupee", True):
        emp_pf = _round_rupee(emp_pf)
        er_eps = _round_rupee(er_eps)
        er_total = _round_rupee(er_total_raw)
    else:
        er_total = er_total_raw
    er_epf = max(0, er_total - er_eps)
    return dict(
        emp_pf=emp_pf,
        er_epf=er_epf,
        er_eps=er_eps,
        er_total=er_total,
        pf_base=pf_base,
        eps_base=min(pf_base_raw, cap) if cap else pf_base_raw,
    )


def calc_esi(db, esi_gross_paise, as_of_date, *, applicable=True):
    if not applicable or esi_gross_paise <= 0:
        return dict(applicable=False, emp_esi=0, er_esi=0)
    rule = get_rule(db, "ESI", "", as_of_date)
    if not rule:
        raise ValueError(f"No ESI statutory rule active on {as_of_date}.")
    cfg = rule["config"]
    if esi_gross_paise > int(cfg["wage_ceiling_paise"]):
        return dict(applicable=False, emp_esi=0, er_esi=0)
    emp_raw = (esi_gross_paise * int(cfg["emp_bps"]) + 9999) // 10000
    er_raw = (esi_gross_paise * int(cfg["er_bps"]) + 9999) // 10000
    if cfg.get("ceil_rupee", True):
        emp_esi = _ceil_rupee(emp_raw)
        er_esi = _ceil_rupee(er_raw)
    else:
        emp_esi, er_esi = emp_raw, er_raw
    return dict(applicable=True, emp_esi=emp_esi, er_esi=er_esi)


def calc_pt(db, gross_paise, state_code, as_of_date, *, applicable=True):
    if not applicable or gross_paise <= 0:
        return 0
    rule = get_rule(db, "PT", state_code, as_of_date)
    if not rule:
        return 0
    cfg = rule["config"]
    tax = 0
    for slab in cfg.get("slabs", []):
        mx = slab.get("max_paise")
        if mx is None or gross_paise <= int(mx):
            tax = int(slab["tax_paise"])
            break
    if (
        tax > 0
        and cfg.get("feb_override_paise") is not None
        and b.iso(as_of_date)[5:7] == "02"
    ):
        tax = int(cfg["feb_override_paise"])
    return tax


def calc_annual_tds(db, annual_gross_paise, regime, as_of_date, *, deductions_paise=0):
    if annual_gross_paise <= 0:
        return dict(
            taxable_paise=0,
            slab_tax_paise=0,
            rebate_paise=0,
            cess_paise=0,
            annual_tds_paise=0,
            monthly_tds_paise=0,
        )
    reg = (regime or "New").strip().upper()
    rule = get_rule(db, "TDS", reg, as_of_date)
    if not rule:
        raise ValueError(f"No TDS rule for regime {regime!r} active on {as_of_date}.")
    cfg = rule["config"]
    std_ded = int(cfg.get("std_deduction_paise", 0))
    taxable = max(0, int(annual_gross_paise) - std_ded - int(deductions_paise))

    prev_max = 0
    slab_tax = 0
    for slab in cfg.get("slabs", []):
        mx = slab.get("max_paise")
        rate_bps = int(slab["rate_bps"])
        if mx is None:
            band = max(0, taxable - prev_max)
            slab_tax += (band * rate_bps + 5000) // 10000
            break
        mx_i = int(mx)
        if taxable > prev_max:
            band = min(taxable, mx_i) - prev_max
            slab_tax += (band * rate_bps + 5000) // 10000
        prev_max = mx_i
        if taxable <= mx_i:
            break

    rebate_limit = int(cfg.get("rebate_limit_paise", 0))
    rebate = slab_tax if (rebate_limit and taxable <= rebate_limit) else 0
    after_rebate = max(0, slab_tax - rebate)
    cess = (after_rebate * int(cfg.get("cess_bps", 400)) + 5000) // 10000
    annual_tds = _round_rupee(after_rebate + cess)
    monthly_tds = _round_rupee((annual_tds + 6) // 12) if annual_tds else 0
    return dict(
        taxable_paise=taxable,
        slab_tax_paise=slab_tax,
        rebate_paise=rebate,
        cess_paise=cess,
        annual_tds_paise=annual_tds,
        monthly_tds_paise=monthly_tds,
    )


def _fetch_run_items(db, run_ref):
    run = db.execute(
        "SELECT id, ref, period_start, period_end, pay_date, status FROM payroll_runs WHERE ref=?",
        (b.key(run_ref),),
    ).fetchone()
    if not run:
        raise ValueError(f"Unknown payroll run {run_ref!r}.")
    items = db.execute(
        """SELECT e.emp_code, e.name, e.uan, e.esic_no, e.pan, e.state_code,
                  i.gross_paise, i.basic_paise, i.pf_emp_paise, i.pf_er_paise,
                  i.esi_emp_paise, i.esi_er_paise, i.pt_paise, i.tds_paise,
                  i.paid_days_milli, i.lop_days_milli, i.breakdown_json
           FROM payroll_items i
           JOIN employees e ON e.id = i.emp_id
           WHERE i.run_id=? ORDER BY e.emp_code""",
        (run[0],),
    ).fetchall()
    return run, items


def pf_ecr_report(path, run_ref):
    """Generate EPFO ECR (#~# delimited) working paper for a payroll run."""
    with b.transaction(path) as db:
        authorize_payroll(db, "Viewer")
        run, items = _fetch_run_items(db, run_ref)
        rows = []
        lines = []
        tot_emp = tot_eps = tot_epf = 0
        for r in items:
            emp_code, name, uan, _esic, _pan, _sc, gross, basic, pf_emp, pf_er, _ee, _er, _pt, _tds, _pd, lop_m, bjson = r
            if pf_emp == 0 and pf_er == 0:
                continue
            bd = json.loads(bjson)
            pf_base = int(bd.get("pf_base_paise", min(basic, 1500000)))
            eps_base = int(bd.get("eps_base_paise", pf_base))
            er_eps = int(bd.get("pf_er_eps_paise", 0))
            er_epf = max(0, pf_er - er_eps)
            ncp_days = lop_m // 1000
            rows.append(
                dict(
                    emp_code=emp_code,
                    name=name,
                    uan=uan,
                    gross_paise=gross,
                    epf_wages_paise=pf_base,
                    eps_wages_paise=eps_base,
                    emp_pf_paise=pf_emp,
                    er_eps_paise=er_eps,
                    er_epf_paise=er_epf,
                    ncp_days=ncp_days,
                )
            )
            lines.append(
                "#~#".join(
                    [
                        uan,
                        name.upper(),
                        str(gross // 100),
                        str(pf_base // 100),
                        str(eps_base // 100),
                        str(eps_base // 100),
                        str(pf_emp // 100),
                        str(er_eps // 100),
                        str(er_epf // 100),
                        str(ncp_days),
                        "0",
                    ]
                )
            )
            tot_emp += pf_emp
            tot_eps += er_eps
            tot_epf += er_epf
        return dict(
            run_ref=run[1],
            period_start=run[2],
            period_end=run[3],
            rows=rows,
            totals=dict(emp_pf_paise=tot_emp, er_eps_paise=tot_eps, er_epf_paise=tot_epf),
            ecr_text="\n".join(lines),
            disclaimer=DISCLAIMER,
        )


def esi_return_report(path, run_ref):
    """Generate ESIC monthly contribution working paper CSV."""
    with b.transaction(path) as db:
        authorize_payroll(db, "Viewer")
        run, items = _fetch_run_items(db, run_ref)
        rows = []
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["IP Number", "Employee Name", "Paid Days", "Gross INR", "Emp ESI INR", "Er ESI INR", "Total ESI INR"])
        tot_emp = tot_er = 0
        for r in items:
            emp_code, name, _uan, esic, _pan, _sc, gross, _basic, _pe, _pr, esi_emp, esi_er, _pt, _tds, paid_m, _lop, _bj = r
            if esi_emp == 0 and esi_er == 0:
                continue
            rows.append(
                dict(
                    emp_code=emp_code,
                    name=name,
                    esic_no=esic,
                    paid_days=paid_m / 1000,
                    gross_paise=gross,
                    emp_esi_paise=esi_emp,
                    er_esi_paise=esi_er,
                )
            )
            w.writerow([esic, name, f"{paid_m/1000:.2f}", b.rupees(gross), b.rupees(esi_emp), b.rupees(esi_er), b.rupees(esi_emp + esi_er)])
            tot_emp += esi_emp
            tot_er += esi_er
        return dict(
            run_ref=run[1],
            rows=rows,
            totals=dict(emp_esi_paise=tot_emp, er_esi_paise=tot_er, total_paise=tot_emp + tot_er),
            csv_text=buf.getvalue(),
            disclaimer=DISCLAIMER,
        )


def pt_return_report(path, run_ref):
    """Generate state-wise Professional Tax working paper."""
    with b.transaction(path) as db:
        authorize_payroll(db, "Viewer")
        run, items = _fetch_run_items(db, run_ref)
        by_state = defaultdict(lambda: dict(count=0, gross_paise=0, pt_paise=0))
        rows = []
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["State Code", "Emp Code", "Employee Name", "Gross INR", "PT INR"])
        total = 0
        for r in items:
            emp_code, name, _uan, _esic, _pan, sc, gross, _b, _pe, _pr, _ee, _er, pt, _tds, _pd, _lp, _bj = r
            if pt == 0:
                continue
            rows.append(dict(state_code=sc, emp_code=emp_code, name=name, gross_paise=gross, pt_paise=pt))
            st = by_state[sc]
            st["count"] += 1
            st["gross_paise"] += gross
            st["pt_paise"] += pt
            total += pt
            w.writerow([sc, emp_code, name, b.rupees(gross), b.rupees(pt)])
        return dict(
            run_ref=run[1],
            by_state=dict(by_state),
            rows=rows,
            totals=dict(pt_paise=total),
            csv_text=buf.getvalue(),
            disclaimer=DISCLAIMER,
        )


def tds_salary_report(path, fy_start_year):
    """Generate FY Form 24Q salary TDS working paper across posted payroll runs."""
    fy_start = f"{int(fy_start_year)}-04-01"
    fy_end = f"{int(fy_start_year) + 1}-03-31"
    with b.transaction(path) as db:
        authorize_payroll(db, "Viewer")
        agg = defaultdict(lambda: dict(name="", pan="", gross_paise=0, tds_paise=0, months=0))
        for emp_code, name, pan, gross, tds in db.execute(
            """SELECT e.emp_code, e.name, e.pan, i.gross_paise, i.tds_paise
               FROM payroll_items i
               JOIN payroll_runs r ON r.id = i.run_id
               JOIN employees e ON e.id = i.emp_id
               WHERE r.period_start >= ? AND r.period_end <= ?
                 AND r.status IN ('Posted', 'Paid')
               ORDER BY e.emp_code""",
            (fy_start, fy_end),
        ).fetchall():
            rec = agg[emp_code]
            rec["name"] = name
            rec["pan"] = pan
            rec["gross_paise"] += gross
            rec["tds_paise"] += tds
            rec["months"] += 1
        rows = []
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Emp Code", "Employee Name", "PAN", "Months", "Gross INR", "TDS Deducted INR"])
        tot_gross = tot_tds = 0
        for code, rec in sorted(agg.items()):
            rows.append(dict(emp_code=code, **rec))
            tot_gross += rec["gross_paise"]
            tot_tds += rec["tds_paise"]
            w.writerow([code, rec["name"], rec["pan"], rec["months"], b.rupees(rec["gross_paise"]), b.rupees(rec["tds_paise"])])
        return dict(
            fy=f"{int(fy_start_year)}-{str(int(fy_start_year)+1)[-2:]}",
            rows=rows,
            totals=dict(gross_paise=tot_gross, tds_paise=tot_tds),
            csv_text=buf.getvalue(),
            disclaimer=DISCLAIMER,
        )
