"""Versioned schema upgrades (v1 -> v2 -> v3 -> v4 -> v5) and reversible rollback."""

import hashlib
import json
import secrets
from pathlib import Path
import sqlite3
from contextlib import closing

SCHEMA_VERSION = 9
SUPPORTED_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9)

BUILTIN_TYPES = (
    "Payment",
    "Receipt",
    "Contra",
    "Journal",
    "Sales",
    "Purchase",
    "Credit Note",
    "Debit Note",
    "Opening",
)

V3_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS schema_migrations(
        version INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        applied_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        checksum TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS ledger_meta(
        code TEXT PRIMARY KEY REFERENCES accounts(code),
        ledger_id TEXT UNIQUE NOT NULL,
        name_key TEXT UNIQUE NOT NULL,
        archived INTEGER NOT NULL DEFAULT 0,
        archived_at TEXT,
        archived_reason TEXT NOT NULL DEFAULT '',
        system_role TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS ledger_aliases(
        alias_key TEXT PRIMARY KEY,
        alias TEXT NOT NULL,
        code TEXT NOT NULL REFERENCES accounts(code)
    )""",
    """CREATE TABLE IF NOT EXISTS journal_lines(
        seq INTEGER NOT NULL REFERENCES journal(seq),
        line_no INTEGER NOT NULL,
        account_code TEXT NOT NULL REFERENCES accounts(code),
        ledger_id TEXT NOT NULL,
        amount INTEGER NOT NULL,
        PRIMARY KEY(seq, line_no)
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_types(
        name TEXT PRIMARY KEY,
        base_type TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        requires_approval INTEGER NOT NULL DEFAULT 0,
        description TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_series(
        name TEXT PRIMARY KEY,
        voucher_type TEXT NOT NULL,
        prefix TEXT NOT NULL,
        suffix TEXT NOT NULL DEFAULT '',
        width INTEGER NOT NULL DEFAULT 4,
        next_num INTEGER NOT NULL DEFAULT 1,
        active INTEGER NOT NULL DEFAULT 1,
        UNIQUE(voucher_type, prefix, suffix)
    )""",
    """CREATE TABLE IF NOT EXISTS voucher_drafts(
        id INTEGER PRIMARY KEY,
        ref TEXT NOT NULL,
        voucher_type TEXT NOT NULL,
        day TEXT NOT NULL,
        memo TEXT NOT NULL,
        lines TEXT NOT NULL,
        status TEXT NOT NULL,
        effective_date TEXT,
        auto_reverse_date TEXT,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        posted_seq INTEGER UNIQUE REFERENCES journal(seq)
    )""",
    """CREATE TABLE IF NOT EXISTS auto_reversals(
        source_seq INTEGER PRIMARY KEY REFERENCES journal(seq),
        reverse_date TEXT NOT NULL,
        memo TEXT NOT NULL,
        reversed_seq INTEGER UNIQUE REFERENCES journal(seq),
        status TEXT NOT NULL DEFAULT 'Scheduled'
    )""",
    """CREATE TABLE IF NOT EXISTS approval_requests(
        id INTEGER PRIMARY KEY,
        action TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        payload TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        reason TEXT NOT NULL,
        maker TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending',
        approver TEXT,
        decision_reason TEXT,
        decided_utc TEXT,
        result_seq INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS audit_chain(
        event_id INTEGER PRIMARY KEY REFERENCES events(id),
        prev_hash TEXT NOT NULL,
        event_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS audit_keys(
        key_id TEXT PRIMARY KEY,
        algorithm TEXT NOT NULL,
        private_pem BLOB NOT NULL,
        public_pem BLOB NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS company_recovery_codes(
        id INTEGER PRIMARY KEY,
        code_hash BLOB NOT NULL,
        salt BLOB NOT NULL,
        used_utc TEXT,
        used_by TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS company_settings(
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
)

V3_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_journal_lines_account ON journal_lines(account_code, seq)",
    "CREATE INDEX IF NOT EXISTS idx_journal_lines_ledger ON journal_lines(ledger_id, seq)",
)

V3_TRIGGER_STATEMENTS = (
    "CREATE TRIGGER IF NOT EXISTS immutable_journal_lines_update BEFORE UPDATE ON journal_lines BEGIN SELECT RAISE(ABORT,'Use reversal'); END",
    "CREATE TRIGGER IF NOT EXISTS immutable_journal_lines_delete BEFORE DELETE ON journal_lines BEGIN SELECT RAISE(ABORT,'Use reversal'); END",
    "CREATE TRIGGER IF NOT EXISTS keep_audit_chain_UPDATE BEFORE UPDATE ON audit_chain BEGIN SELECT RAISE(ABORT,'History is read only'); END",
    "CREATE TRIGGER IF NOT EXISTS keep_audit_chain_DELETE BEFORE DELETE ON audit_chain BEGIN SELECT RAISE(ABORT,'History is read only'); END",
)

# Reverse FK dependency order for safe rollback.
V3_TABLES_DROP_ORDER = (
    "company_settings",
    "company_recovery_codes",
    "audit_keys",
    "audit_chain",
    "approval_requests",
    "auto_reversals",
    "voucher_drafts",
    "voucher_series",
    "voucher_types",
    "journal_lines",
    "ledger_aliases",
    "ledger_meta",
    "schema_migrations",
)

V3_TRIGGERS_DROP = (
    "immutable_journal_lines_update",
    "immutable_journal_lines_delete",
    "keep_audit_chain_UPDATE",
    "keep_audit_chain_DELETE",
)

V3_INDEXES_DROP = (
    "idx_journal_lines_account",
    "idx_journal_lines_ledger",
)

SYSTEM_ROLES = {
    "retained earnings": "retained_earnings",
    "stock control": "stock_control",
    "production wip": "production_wip",
}

V4_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS party_addresses(
        id INTEGER PRIMARY KEY,
        account_code TEXT NOT NULL REFERENCES accounts(code),
        label TEXT NOT NULL,
        kind TEXT NOT NULL,
        address TEXT NOT NULL,
        state_code TEXT NOT NULL DEFAULT '',
        gstin TEXT NOT NULL DEFAULT '',
        is_default INTEGER NOT NULL DEFAULT 0,
        UNIQUE(account_code, label)
    )""",
    """CREATE TABLE IF NOT EXISTS unit_conversions(
        sku TEXT NOT NULL,
        unit_key TEXT NOT NULL,
        unit_name TEXT NOT NULL,
        factor_milli INTEGER NOT NULL,
        PRIMARY KEY(sku, unit_key)
    )""",
    """CREATE TABLE IF NOT EXISTS commercial_docs(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        display_ref TEXT NOT NULL,
        doc_type TEXT NOT NULL,
        day TEXT NOT NULL,
        party_code TEXT NOT NULL REFERENCES accounts(code),
        billing_address TEXT NOT NULL DEFAULT '',
        shipping_address TEXT NOT NULL DEFAULT '',
        gstin TEXT NOT NULL DEFAULT '',
        recipient_gstin TEXT NOT NULL DEFAULT '',
        place_of_supply TEXT NOT NULL DEFAULT '',
        supply_type TEXT NOT NULL DEFAULT 'Non-GST',
        pricing TEXT NOT NULL DEFAULT 'Exclusive',
        parent_doc_id INTEGER REFERENCES commercial_docs(id),
        status TEXT NOT NULL DEFAULT 'Open',
        subtotal_paise INTEGER NOT NULL,
        discount_paise INTEGER NOT NULL DEFAULT 0,
        tax_paise INTEGER NOT NULL DEFAULT 0,
        total_paise INTEGER NOT NULL,
        cogs_paise INTEGER NOT NULL DEFAULT 0,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        pdf BLOB,
        memo TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS commercial_lines(
        id INTEGER PRIMARY KEY,
        doc_id INTEGER NOT NULL REFERENCES commercial_docs(id),
        line_no INTEGER NOT NULL,
        sku TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL,
        ledger_code TEXT NOT NULL REFERENCES accounts(code),
        hsn TEXT NOT NULL DEFAULT '',
        qty_milli INTEGER NOT NULL,
        unit TEXT NOT NULL DEFAULT '',
        base_qty_milli INTEGER NOT NULL,
        rate_paise INTEGER NOT NULL,
        discount_paise INTEGER NOT NULL DEFAULT 0,
        taxable_paise INTEGER NOT NULL,
        cgst_paise INTEGER NOT NULL DEFAULT 0,
        sgst_paise INTEGER NOT NULL DEFAULT 0,
        igst_paise INTEGER NOT NULL DEFAULT 0,
        cess_paise INTEGER NOT NULL DEFAULT 0,
        line_total_paise INTEGER NOT NULL,
        batch TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        reservation_ref TEXT NOT NULL DEFAULT '',
        parent_line_id INTEGER REFERENCES commercial_lines(id),
        fulfilled_qty_milli INTEGER NOT NULL DEFAULT 0,
        returned_qty_milli INTEGER NOT NULL DEFAULT 0,
        cost_paise INTEGER NOT NULL DEFAULT 0
    )""",
)

V4_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_commercial_docs_party ON commercial_docs(party_code, day)",
    "CREATE INDEX IF NOT EXISTS idx_commercial_lines_doc ON commercial_lines(doc_id, line_no)",
)

V4_TABLES_DROP_ORDER = (
    "commercial_lines",
    "commercial_docs",
    "unit_conversions",
    "party_addresses",
)

V4_INDEXES_DROP = (
    "idx_commercial_lines_doc",
    "idx_commercial_docs_party",
)

V4_CHECKSUM = hashlib.sha256(
    "\n".join(V4_TABLE_STATEMENTS + V4_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()

V5_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS jobwork_orders(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        direction TEXT NOT NULL,
        day TEXT NOT NULL,
        due_day TEXT NOT NULL DEFAULT '',
        contractor_code TEXT NOT NULL REFERENCES accounts(code),
        output_sku TEXT NOT NULL DEFAULT '',
        planned_milli INTEGER NOT NULL DEFAULT 0,
        processing_fee_paise INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'Open',
        memo TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS jobwork_moves(
        id INTEGER PRIMARY KEY,
        order_id INTEGER NOT NULL REFERENCES jobwork_orders(id),
        ref TEXT UNIQUE NOT NULL,
        day TEXT NOT NULL,
        move_type TEXT NOT NULL,
        sku TEXT NOT NULL,
        batch TEXT NOT NULL DEFAULT '',
        qty_milli INTEGER NOT NULL,
        location TEXT NOT NULL DEFAULT '',
        value_paise INTEGER NOT NULL DEFAULT 0,
        loss_type TEXT NOT NULL DEFAULT '',
        seq INTEGER REFERENCES journal(seq),
        memo TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS payroll_access(
        user_name TEXT PRIMARY KEY,
        level TEXT NOT NULL,
        granted_by TEXT NOT NULL,
        granted_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS employee_groups(
        name TEXT PRIMARY KEY,
        department TEXT NOT NULL DEFAULT '',
        cost_centre TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS employees(
        id INTEGER PRIMARY KEY,
        emp_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        group_name TEXT NOT NULL DEFAULT 'General',
        designation TEXT NOT NULL DEFAULT '',
        join_date TEXT NOT NULL,
        exit_date TEXT NOT NULL DEFAULT '',
        state_code TEXT NOT NULL DEFAULT '27',
        pan TEXT NOT NULL DEFAULT '',
        uan TEXT NOT NULL DEFAULT '',
        esic_no TEXT NOT NULL DEFAULT '',
        bank_account TEXT NOT NULL DEFAULT '',
        ifsc TEXT NOT NULL DEFAULT '',
        tax_regime TEXT NOT NULL DEFAULT 'New',
        pf_applicable INTEGER NOT NULL DEFAULT 1,
        esi_applicable INTEGER NOT NULL DEFAULT 1,
        pt_applicable INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL DEFAULT 'Active',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS shifts(
        name TEXT PRIMARY KEY,
        start_time TEXT NOT NULL,
        end_time TEXT NOT NULL,
        work_hours_milli INTEGER NOT NULL,
        grace_mins INTEGER NOT NULL DEFAULT 0,
        overtime_mult_bps INTEGER NOT NULL DEFAULT 15000
    )""",
    """CREATE TABLE IF NOT EXISTS salary_structures(
        id INTEGER PRIMARY KEY,
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        effective_from TEXT NOT NULL,
        basic_paise INTEGER NOT NULL,
        hra_paise INTEGER NOT NULL DEFAULT 0,
        allowances_json TEXT NOT NULL DEFAULT '{}',
        piece_rate_paise INTEGER NOT NULL DEFAULT 0,
        overtime_hourly_paise INTEGER NOT NULL DEFAULT 0,
        reason TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        UNIQUE(emp_id, effective_from)
    )""",
    """CREATE TABLE IF NOT EXISTS attendance(
        id INTEGER PRIMARY KEY,
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        day TEXT NOT NULL,
        status TEXT NOT NULL,
        shift_name TEXT NOT NULL DEFAULT '',
        hours_milli INTEGER NOT NULL DEFAULT 0,
        overtime_milli INTEGER NOT NULL DEFAULT 0,
        units_produced_milli INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        UNIQUE(emp_id, day)
    )""",
    """CREATE TABLE IF NOT EXISTS leave_balances(
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        leave_type TEXT NOT NULL,
        fy TEXT NOT NULL,
        opening_milli INTEGER NOT NULL DEFAULT 0,
        accrued_milli INTEGER NOT NULL DEFAULT 0,
        used_milli INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(emp_id, leave_type, fy)
    )""",
    """CREATE TABLE IF NOT EXISTS pay_heads(
        name TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        calc_type TEXT NOT NULL,
        ledger_code TEXT NOT NULL REFERENCES accounts(code),
        taxable INTEGER NOT NULL DEFAULT 1,
        pf_wage INTEGER NOT NULL DEFAULT 0,
        esi_wage INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS employee_advances(
        id INTEGER PRIMARY KEY,
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        ref TEXT UNIQUE NOT NULL,
        day TEXT NOT NULL,
        amount_paise INTEGER NOT NULL,
        monthly_deduction_paise INTEGER NOT NULL,
        balance_paise INTEGER NOT NULL,
        bank_code TEXT NOT NULL REFERENCES accounts(code),
        seq INTEGER UNIQUE REFERENCES journal(seq),
        status TEXT NOT NULL DEFAULT 'Open',
        memo TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS payroll_runs(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        period_start TEXT NOT NULL,
        period_end TEXT NOT NULL,
        pay_date TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Draft',
        gross_paise INTEGER NOT NULL DEFAULT 0,
        deductions_paise INTEGER NOT NULL DEFAULT 0,
        employer_contrib_paise INTEGER NOT NULL DEFAULT 0,
        net_paise INTEGER NOT NULL DEFAULT 0,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        payment_seq INTEGER UNIQUE REFERENCES journal(seq),
        payment_day TEXT NOT NULL DEFAULT '',
        bank_code TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        UNIQUE(period_start, period_end)
    )""",
    """CREATE TABLE IF NOT EXISTS payroll_items(
        id INTEGER PRIMARY KEY,
        run_id INTEGER NOT NULL REFERENCES payroll_runs(id),
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        paid_days_milli INTEGER NOT NULL,
        lop_days_milli INTEGER NOT NULL,
        total_days_milli INTEGER NOT NULL,
        basic_paise INTEGER NOT NULL,
        hra_paise INTEGER NOT NULL,
        other_earnings_paise INTEGER NOT NULL,
        overtime_paise INTEGER NOT NULL,
        production_paise INTEGER NOT NULL,
        bonus_paise INTEGER NOT NULL,
        arrears_paise INTEGER NOT NULL,
        reimbursement_paise INTEGER NOT NULL,
        gross_paise INTEGER NOT NULL,
        pf_emp_paise INTEGER NOT NULL,
        esi_emp_paise INTEGER NOT NULL,
        pt_paise INTEGER NOT NULL,
        tds_paise INTEGER NOT NULL,
        advance_recovery_paise INTEGER NOT NULL,
        other_deductions_paise INTEGER NOT NULL,
        total_deductions_paise INTEGER NOT NULL,
        pf_er_paise INTEGER NOT NULL,
        esi_er_paise INTEGER NOT NULL,
        net_paise INTEGER NOT NULL,
        breakdown_json TEXT NOT NULL,
        payslip_pdf BLOB,
        UNIQUE(run_id, emp_id)
    )""",
    """CREATE TABLE IF NOT EXISTS employee_settlements(
        id INTEGER PRIMARY KEY,
        emp_id INTEGER NOT NULL REFERENCES employees(id),
        ref TEXT UNIQUE NOT NULL,
        exit_date TEXT NOT NULL,
        settle_date TEXT NOT NULL,
        pending_salary_paise INTEGER NOT NULL DEFAULT 0,
        leave_encashment_paise INTEGER NOT NULL DEFAULT 0,
        gratuity_paise INTEGER NOT NULL DEFAULT 0,
        bonus_paise INTEGER NOT NULL DEFAULT 0,
        advance_recovery_paise INTEGER NOT NULL DEFAULT 0,
        notice_recovery_paise INTEGER NOT NULL DEFAULT 0,
        tds_paise INTEGER NOT NULL DEFAULT 0,
        net_paise INTEGER NOT NULL DEFAULT 0,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        payment_seq INTEGER UNIQUE REFERENCES journal(seq),
        breakdown_json TEXT NOT NULL DEFAULT '{}',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS payroll_statutory_rules(
        id INTEGER PRIMARY KEY,
        rule_type TEXT NOT NULL,
        state_code TEXT NOT NULL DEFAULT '',
        effective_from TEXT NOT NULL,
        effective_to TEXT NOT NULL DEFAULT '',
        config_json TEXT NOT NULL,
        source_note TEXT NOT NULL DEFAULT '',
        UNIQUE(rule_type, state_code, effective_from)
    )""",
)

V5_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_jobwork_moves_order ON jobwork_moves(order_id, day)",
    "CREATE INDEX IF NOT EXISTS idx_attendance_emp_day ON attendance(emp_id, day)",
    "CREATE INDEX IF NOT EXISTS idx_salary_structures_emp ON salary_structures(emp_id, effective_from)",
    "CREATE INDEX IF NOT EXISTS idx_payroll_items_run ON payroll_items(run_id, emp_id)",
)

V5_TABLES_DROP_ORDER = (
    "payroll_statutory_rules",
    "employee_settlements",
    "payroll_items",
    "payroll_runs",
    "employee_advances",
    "pay_heads",
    "leave_balances",
    "attendance",
    "salary_structures",
    "shifts",
    "employees",
    "employee_groups",
    "payroll_access",
    "jobwork_moves",
    "jobwork_orders",
)

V5_INDEXES_DROP = (
    "idx_payroll_items_run",
    "idx_salary_structures_emp",
    "idx_attendance_emp_day",
    "idx_jobwork_moves_order",
)

V5_CHECKSUM = hashlib.sha256(
    "\n".join(V5_TABLE_STATEMENTS + V5_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()

V6_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS inward_gst(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        day TEXT NOT NULL,
        gstin TEXT NOT NULL,
        supplier_code TEXT NOT NULL REFERENCES accounts(code),
        supplier_gstin TEXT NOT NULL DEFAULT '',
        supplier_type TEXT NOT NULL DEFAULT 'Registered',
        invoice_no TEXT NOT NULL,
        place TEXT NOT NULL,
        hsn TEXT NOT NULL,
        qty_milli INTEGER NOT NULL DEFAULT 1000,
        rate_bps INTEGER NOT NULL DEFAULT 0,
        cess_bps INTEGER NOT NULL DEFAULT 0,
        specific_cess_paise INTEGER NOT NULL DEFAULT 0,
        taxable_paise INTEGER NOT NULL,
        cgst_paise INTEGER NOT NULL DEFAULT 0,
        sgst_paise INTEGER NOT NULL DEFAULT 0,
        igst_paise INTEGER NOT NULL DEFAULT 0,
        cess_paise INTEGER NOT NULL DEFAULT 0,
        total_paise INTEGER NOT NULL,
        rcm INTEGER NOT NULL DEFAULT 0,
        blocked_17_5 INTEGER NOT NULL DEFAULT 0,
        itc_eligible INTEGER NOT NULL DEFAULT 1,
        expense_code TEXT NOT NULL REFERENCES accounts(code),
        seq INTEGER UNIQUE REFERENCES journal(seq),
        memo TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS gst_advance_adjustments(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        day TEXT NOT NULL,
        advance_ref TEXT NOT NULL,
        invoice_ref TEXT NOT NULL,
        taxable_paise INTEGER NOT NULL,
        cgst_paise INTEGER NOT NULL DEFAULT 0,
        sgst_paise INTEGER NOT NULL DEFAULT 0,
        igst_paise INTEGER NOT NULL DEFAULT 0,
        cess_paise INTEGER NOT NULL DEFAULT 0,
        total_paise INTEGER NOT NULL,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS tax_challans(
        id INTEGER PRIMARY KEY,
        ref TEXT UNIQUE NOT NULL,
        cin TEXT UNIQUE NOT NULL,
        day TEXT NOT NULL,
        tan TEXT NOT NULL,
        tax_type TEXT NOT NULL,
        bsr TEXT NOT NULL,
        serial TEXT NOT NULL,
        bank_code TEXT NOT NULL REFERENCES accounts(code),
        total_paise INTEGER NOT NULL,
        seq INTEGER UNIQUE REFERENCES journal(seq),
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS tax_challan_allocations(
        id INTEGER PRIMARY KEY,
        challan_id INTEGER NOT NULL REFERENCES tax_challans(id),
        entry_ref TEXT NOT NULL,
        amount_paise INTEGER NOT NULL,
        UNIQUE(challan_id, entry_ref)
    )""",
    """CREATE TABLE IF NOT EXISTS msme_terms(
        supplier_code TEXT PRIMARY KEY REFERENCES accounts(code),
        udyam_no TEXT NOT NULL DEFAULT '',
        size TEXT NOT NULL DEFAULT 'Other',
        written_agreement INTEGER NOT NULL DEFAULT 0,
        agreement_days INTEGER NOT NULL DEFAULT 15,
        evidence TEXT NOT NULL DEFAULT '',
        updated_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS msme_disputes(
        bill_ref TEXT PRIMARY KEY,
        disputed INTEGER NOT NULL DEFAULT 1,
        reason TEXT NOT NULL DEFAULT '',
        day TEXT NOT NULL,
        actor TEXT NOT NULL
    )""",
)

V6_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_inward_gst_period ON inward_gst(gstin, day)",
    "CREATE INDEX IF NOT EXISTS idx_gst_adv_adj_adv ON gst_advance_adjustments(advance_ref)",
    "CREATE INDEX IF NOT EXISTS idx_tax_challans_tan ON tax_challans(tan, tax_type, day)",
)

V6_TABLES_DROP_ORDER = (
    "msme_disputes",
    "msme_terms",
    "tax_challan_allocations",
    "tax_challans",
    "gst_advance_adjustments",
    "inward_gst",
)

V6_INDEXES_DROP = (
    "idx_tax_challans_tan",
    "idx_gst_adv_adj_adv",
    "idx_inward_gst_period",
)

V6_CHECKSUM = hashlib.sha256(
    "\n".join(V6_TABLE_STATEMENTS + V6_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()

V7_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS server_sessions(
        token_hash TEXT PRIMARY KEY,
        user_name TEXT NOT NULL,
        role TEXT NOT NULL,
        client_info TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        last_seen_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        expires_utc TEXT NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS server_idempotency(
        idempotency_key TEXT PRIMARY KEY,
        user_name TEXT NOT NULL,
        action TEXT NOT NULL,
        status_code INTEGER NOT NULL,
        response_json TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS branch_devices(
        device_id TEXT PRIMARY KEY,
        branch_code TEXT NOT NULL,
        branch_name TEXT NOT NULL,
        secret_hash TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Active',
        last_sync_utc TEXT NOT NULL DEFAULT '',
        revoked_utc TEXT NOT NULL DEFAULT '',
        revoked_reason TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sync_outbox(
        event_id TEXT PRIMARY KEY,
        branch_code TEXT NOT NULL,
        device_id TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        synced_utc TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS sync_inbox(
        event_id TEXT PRIMARY KEY,
        branch_code TEXT NOT NULL,
        device_id TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        payload_hash TEXT NOT NULL,
        status TEXT NOT NULL,
        target_seq INTEGER,
        applied_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sync_conflicts(
        id INTEGER PRIMARY KEY,
        event_id TEXT UNIQUE NOT NULL,
        branch_code TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        entity_key TEXT NOT NULL,
        local_json TEXT NOT NULL,
        remote_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Open',
        resolution TEXT NOT NULL DEFAULT '',
        resolved_by TEXT NOT NULL DEFAULT '',
        resolved_utc TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS closing_checklists(
        id INTEGER PRIMARY KEY,
        period TEXT NOT NULL,
        item_key TEXT NOT NULL,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Open',
        assigned_to TEXT NOT NULL DEFAULT '',
        completed_by TEXT NOT NULL DEFAULT '',
        completed_utc TEXT NOT NULL DEFAULT '',
        note TEXT NOT NULL DEFAULT '',
        UNIQUE(period, item_key)
    )""",
    """CREATE TABLE IF NOT EXISTS review_notes(
        id INTEGER PRIMARY KEY,
        period TEXT NOT NULL,
        target_ref TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL,
        body TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Open',
        resolved_by TEXT NOT NULL DEFAULT '',
        resolved_utc TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
)

V7_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_sync_outbox_status ON sync_outbox(status, created_utc)",
    "CREATE INDEX IF NOT EXISTS idx_sync_conflicts_status ON sync_conflicts(status, created_utc)",
    "CREATE INDEX IF NOT EXISTS idx_review_notes_period ON review_notes(period, status)",
)

V7_TABLES_DROP_ORDER = (
    "review_notes",
    "closing_checklists",
    "sync_conflicts",
    "sync_inbox",
    "sync_outbox",
    "branch_devices",
    "server_idempotency",
    "server_sessions",
)

V7_INDEXES_DROP = (
    "idx_review_notes_period",
    "idx_sync_conflicts_status",
    "idx_sync_outbox_status",
)

V7_CHECKSUM = hashlib.sha256(
    "\n".join(V7_TABLE_STATEMENTS + V7_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()

V8_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS api_keys(
        key_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        key_hash TEXT UNIQUE NOT NULL,
        scopes_json TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        revoked_utc TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS webhook_subscriptions(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        events_json TEXT NOT NULL,
        secret TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS webhook_deliveries(
        id INTEGER PRIMARY KEY,
        subscription_id INTEGER NOT NULL REFERENCES webhook_subscriptions(id),
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        signature TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        last_error TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        delivered_utc TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS extensions(
        ext_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        permissions_json TEXT NOT NULL,
        manifest_json TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        installed_by TEXT NOT NULL,
        installed_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS custom_fields(
        id INTEGER PRIMARY KEY,
        entity_type TEXT NOT NULL,
        field_key TEXT NOT NULL,
        label TEXT NOT NULL,
        field_type TEXT NOT NULL,
        required INTEGER NOT NULL DEFAULT 0,
        choices_json TEXT NOT NULL DEFAULT '[]',
        default_value TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1,
        UNIQUE(entity_type, field_key)
    )""",
    """CREATE TABLE IF NOT EXISTS custom_field_values(
        field_id INTEGER NOT NULL REFERENCES custom_fields(id),
        entity_ref TEXT NOT NULL,
        value TEXT NOT NULL,
        updated_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL,
        PRIMARY KEY(field_id, entity_ref)
    )""",
    """CREATE TABLE IF NOT EXISTS custom_voucher_forms(
        form_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        base_voucher_type TEXT NOT NULL,
        layout_json TEXT NOT NULL,
        validation_json TEXT NOT NULL DEFAULT '{}',
        active INTEGER NOT NULL DEFAULT 1,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS saved_reports(
        report_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        source TEXT NOT NULL,
        config_json TEXT NOT NULL,
        pinned INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS outbound_messages(
        id INTEGER PRIMARY KEY,
        channel TEXT NOT NULL,
        recipient TEXT NOT NULL,
        subject TEXT NOT NULL,
        body TEXT NOT NULL,
        attachment_ref TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'Pending',
        prepared_by TEXT NOT NULL,
        approved_by TEXT NOT NULL DEFAULT '',
        approved_utc TEXT NOT NULL DEFAULT '',
        sent_utc TEXT NOT NULL DEFAULT '',
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS ui_preferences(
        pref_key TEXT PRIMARY KEY,
        pref_value TEXT NOT NULL,
        updated_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
)

V8_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_status ON webhook_deliveries(status, created_utc)",
    "CREATE INDEX IF NOT EXISTS idx_custom_field_values_ref ON custom_field_values(entity_ref)",
    "CREATE INDEX IF NOT EXISTS idx_outbound_messages_status ON outbound_messages(status, created_utc)",
)

V8_TABLES_DROP_ORDER = (
    "ui_preferences",
    "outbound_messages",
    "saved_reports",
    "custom_voucher_forms",
    "custom_field_values",
    "custom_fields",
    "extensions",
    "webhook_deliveries",
    "webhook_subscriptions",
    "api_keys",
)

V8_INDEXES_DROP = (
    "idx_outbound_messages_status",
    "idx_custom_field_values_ref",
    "idx_webhook_deliveries_status",
)

V8_CHECKSUM = hashlib.sha256(
    "\n".join(V8_TABLE_STATEMENTS + V8_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()

V9_TABLE_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS user_permissions(
        user_name TEXT NOT NULL,
        module TEXT NOT NULL,
        can_read INTEGER NOT NULL DEFAULT 1,
        can_write INTEGER NOT NULL DEFAULT 0,
        can_approve INTEGER NOT NULL DEFAULT 0,
        max_amount_paise INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_name, module)
    )""",
    """CREATE TABLE IF NOT EXISTS backup_schedules(
        id INTEGER PRIMARY KEY,
        cadence TEXT NOT NULL,
        target_dir TEXT NOT NULL,
        retention_count INTEGER NOT NULL DEFAULT 7,
        enabled INTEGER NOT NULL DEFAULT 1,
        last_run_utc TEXT NOT NULL DEFAULT '',
        updated_by TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS backup_runs(
        id INTEGER PRIMARY KEY,
        schedule_id INTEGER REFERENCES backup_schedules(id),
        backup_path TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        verified INTEGER NOT NULL DEFAULT 1,
        status TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS migration_runs(
        id INTEGER PRIMARY KEY,
        source_format TEXT NOT NULL,
        mode TEXT NOT NULL,
        source_file TEXT NOT NULL,
        status TEXT NOT NULL,
        imported_masters INTEGER NOT NULL DEFAULT 0,
        imported_vouchers INTEGER NOT NULL DEFAULT 0,
        quarantined_count INTEGER NOT NULL DEFAULT 0,
        discrepancies_json TEXT NOT NULL DEFAULT '[]',
        report_json TEXT NOT NULL DEFAULT '{}',
        created_by TEXT NOT NULL,
        created_utc TEXT DEFAULT CURRENT_TIMESTAMP NOT NULL
    )""",
)

V9_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_journal_day_seq ON journal(day, seq)",
    "CREATE INDEX IF NOT EXISTS idx_allocations_code_day ON allocations(code, day)",
    "CREATE INDEX IF NOT EXISTS idx_operations_kind_day ON operations(kind, day)",
    "CREATE INDEX IF NOT EXISTS idx_backup_runs_sched ON backup_runs(schedule_id, created_utc)",
)

V9_TABLES_DROP_ORDER = (
    "migration_runs",
    "backup_runs",
    "backup_schedules",
    "user_permissions",
)

V9_INDEXES_DROP = (
    "idx_backup_runs_sched",
    "idx_operations_kind_day",
    "idx_allocations_code_day",
    "idx_journal_day_seq",
)

V9_CHECKSUM = hashlib.sha256(
    "\n".join(V9_TABLE_STATEMENTS + V9_INDEX_STATEMENTS).encode("utf-8")
).hexdigest()


V3_CHECKSUM = hashlib.sha256(
    "\n".join(V3_TABLE_STATEMENTS + V3_INDEX_STATEMENTS + V3_TRIGGER_STATEMENTS).encode(
        "utf-8"
    )
).hexdigest()


def event_digest(event_id, prev_hash, stamp, actor, action, detail):
    payload = json.dumps(
        [event_id, prev_hash, stamp, actor, action, detail],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _generate_signing_key(db):
    if db.execute("SELECT 1 FROM audit_keys LIMIT 1").fetchone():
        return
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    key_id = "KEY-" + secrets.token_hex(6).upper()
    db.execute(
        "INSERT INTO audit_keys(key_id, algorithm, private_pem, public_pem) VALUES(?,?,?,?)",
        (key_id, "Ed25519", private_pem, public_pem),
    )


def _upgrade_v2_to_v3(db, *, fail_hook=None):
    import books as b

    for stmt in V3_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V3_INDEX_STATEMENTS:
        db.execute(stmt)
    for stmt in V3_TRIGGER_STATEMENTS:
        db.execute(stmt)

    # Backfill permanent ledger_meta for all existing accounts.
    used_ids = {r[0] for r in db.execute("SELECT ledger_id FROM ledger_meta")}
    ledger_id_by_code = {
        r[0]: r[1] for r in db.execute("SELECT code, ledger_id FROM ledger_meta")
    }
    for code, name, _cat in db.execute(
        "SELECT code, name, category FROM accounts ORDER BY code"
    ).fetchall():
        if code in ledger_id_by_code:
            continue
        lid = "LDG-" + secrets.token_hex(6).upper()
        while lid in used_ids:
            lid = "LDG-" + secrets.token_hex(6).upper()
        used_ids.add(lid)
        ledger_id_by_code[code] = lid
        db.execute(
            "INSERT INTO ledger_meta(code, ledger_id, name_key, archived, archived_reason, system_role) VALUES(?,?,?,0,'',?)",
            (code, lid, b.key(name), SYSTEM_ROLES.get(code, "")),
        )

    # Backfill normalized journal_lines for all existing journal entries.
    existing_seqs = {
        r[0] for r in db.execute("SELECT DISTINCT seq FROM journal_lines")
    }
    rows_to_insert = []
    for seq, raw in db.execute("SELECT seq, lines FROM journal ORDER BY seq").fetchall():
        if seq in existing_seqs:
            continue
        lines = json.loads(raw)
        for idx, (account_code, amount) in enumerate(lines, 1):
            rows_to_insert.append(
                (seq, idx, account_code, ledger_id_by_code[account_code], amount)
            )
    if rows_to_insert:
        db.executemany(
            "INSERT INTO journal_lines(seq, line_no, account_code, ledger_id, amount) VALUES(?,?,?,?,?)",
            rows_to_insert,
        )

    # Seed built-in voucher types.
    for vtype in BUILTIN_TYPES:
        db.execute(
            "INSERT OR IGNORE INTO voucher_types(name, base_type, active, requires_approval, description) VALUES(?,?,1,0,?)",
            (vtype, vtype, "Built-in voucher type"),
        )

    # Ensure company Ed25519 signing keypair exists.
    _generate_signing_key(db)

    # Backfill tamper-evident SHA-256 audit_chain for existing events.
    existing_chain = {
        r[0] for r in db.execute("SELECT event_id FROM audit_chain")
    }
    prev_hash = "0" * 64
    last_row = db.execute(
        "SELECT event_id, event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    if last_row:
        prev_hash = last_row[1]
    for ev_id, stamp, actor, action, detail in db.execute(
        "SELECT id, stamp, actor, action, detail FROM events ORDER BY id ASC"
    ).fetchall():
        if ev_id in existing_chain:
            prev_hash = db.execute(
                "SELECT event_hash FROM audit_chain WHERE event_id=?", (ev_id,)
            ).fetchone()[0]
            continue
        cur_hash = event_digest(ev_id, prev_hash, stamp, actor, action, detail)
        db.execute(
            "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
            (ev_id, prev_hash, cur_hash),
        )
        prev_hash = cur_hash

    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (2, "controls-v2", "legacy-v2"),
    )
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (3, "phase1-integrity-v3", V3_CHECKSUM),
    )

    if fail_hook is not None:
        fail_hook()

    db.execute("PRAGMA user_version=3")

    # Record audited upgrade event inside the new hash chain.
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v2 → v3"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v3_to_v4(db, *, fail_hook=None):
    for stmt in V4_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V4_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (4, "phase2-unified-commerce-v4", V4_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=4")
    import controls as ctl

    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v3 → v4"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v4_to_v5(db, *, fail_hook=None):
    for stmt in V5_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V5_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO employee_groups(name, department, cost_centre, active) VALUES('General', '', '', 1)"
    )
    db.execute(
        "INSERT OR IGNORE INTO shifts(name, start_time, end_time, work_hours_milli, grace_mins, overtime_mult_bps) VALUES('General', '09:00', '17:00', 8000, 0, 15000)"
    )
    import payroll_compliance

    payroll_compliance.seed_default_rules(db)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (5, "phase3-jobwork-payroll-v5", V5_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=5")
    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v4 → v5"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v5_to_v6(db, *, fail_hook=None):
    for stmt in V6_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V6_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (6, "phase4-indian-tax-v6", V6_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=6")
    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v5 → v6"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v6_to_v7(db, *, fail_hook=None):
    for stmt in V7_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V7_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (7, "phase5-collab-sync-v7", V7_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=7")
    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v6 → v7"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v7_to_v8(db, *, fail_hook=None):
    for stmt in V8_TABLE_STATEMENTS:
        db.execute(stmt)
    for stmt in V8_INDEX_STATEMENTS:
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (8, "phase6-api-plugins-ux-v8", V8_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=8")
    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v7 → v8"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def _upgrade_v8_to_v9(db, *, fail_hook=None):
    for stmt in V9_TABLE_STATEMENTS:
        db.execute(stmt)
    has_ops = bool(
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'"
        ).fetchone()
    )
    for stmt in V9_INDEX_STATEMENTS:
        if "ON operations(" in stmt and not has_ops:
            continue
        db.execute(stmt)
    db.execute(
        "INSERT OR IGNORE INTO schema_migrations(version, name, checksum) VALUES(?,?,?)",
        (9, "phase7-security-perf-migration-v9", V9_CHECKSUM),
    )
    if fail_hook is not None:
        fail_hook()
    db.execute("PRAGMA user_version=9")
    prev_row = db.execute(
        "SELECT event_hash FROM audit_chain ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    prev_hash = prev_row[0] if prev_row else "0" * 64
    actor = "Local owner"
    try:
        actor = db.execute("SELECT actor()").fetchone()[0]
    except sqlite3.OperationalError:
        pass
    cur = db.execute(
        "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
        (actor, "Schema upgrade", "v8 → v9"),
    )
    ev_id = cur.lastrowid
    ev_stamp, ev_actor, ev_action, ev_detail = db.execute(
        "SELECT stamp, actor, action, detail FROM events WHERE id=?", (ev_id,)
    ).fetchone()
    new_hash = event_digest(ev_id, prev_hash, ev_stamp, ev_actor, ev_action, ev_detail)
    db.execute(
        "INSERT INTO audit_chain(event_id, prev_hash, event_hash) VALUES(?,?,?)",
        (ev_id, prev_hash, new_hash),
    )


def upgrade(db, *, target=SCHEMA_VERSION, fail_hook=None):
    """Upgrade database schema inside the caller's existing transaction."""
    if target not in SUPPORTED_VERSIONS:
        raise ValueError(f"Unsupported target schema version: {target}.")
    ver = db.execute("PRAGMA user_version").fetchone()[0]
    if ver == 1 and target >= 2:
        import controls as ctl

        ctl._upgrade_v1_to_v2(db)
        ver = 2
    if ver == 2 and target >= 3:
        _upgrade_v2_to_v3(db, fail_hook=fail_hook if target == 3 else None)
        ver = 3
    if ver == 3 and target >= 4:
        _upgrade_v3_to_v4(db, fail_hook=fail_hook if target == 4 else None)
        ver = 4
    if ver == 4 and target >= 5:
        _upgrade_v4_to_v5(db, fail_hook=fail_hook if target == 5 else None)
        ver = 5
    if ver == 5 and target >= 6:
        _upgrade_v5_to_v6(db, fail_hook=fail_hook if target == 6 else None)
        ver = 6
    if ver == 6 and target >= 7:
        _upgrade_v6_to_v7(db, fail_hook=fail_hook if target == 7 else None)
        ver = 7
    if ver == 7 and target >= 8:
        _upgrade_v7_to_v8(db, fail_hook=fail_hook if target == 8 else None)
        ver = 8
    if ver == 8 and target >= 9:
        _upgrade_v8_to_v9(db, fail_hook=fail_hook if target == 9 else None)
        ver = 9
    return ver


def history(path):
    """Return applied migration records for a company file."""
    import books as b

    with b.transaction(path) as db:
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone():
            rows = db.execute(
                "SELECT version, name, applied_utc, checksum FROM schema_migrations ORDER BY version"
            ).fetchall()
            return [
                dict(version=v, name=n, applied_utc=t, checksum=c)
                for v, n, t, c in rows
            ]
        out = [dict(version=1, name="journal-v1", applied_utc="", checksum="legacy-v1")]
        if ver >= 2:
            out.append(
                dict(version=2, name="controls-v2", applied_utc="", checksum="legacy-v2")
            )
        return out


def rollback(path, target_version=2, reason="Migration rollback", *, force=False):
    """Reversibly roll back a company file (v9 -> v8 -> v7 -> v6 -> v5 -> v4 -> v3 -> v2) (Owner only)."""
    import books as b
    import controls as ctl

    if target_version not in (2, 3, 4, 5, 6, 7, 8):
        raise ValueError("Only rollback to schema version 2, 3, 4, 5, 6, 7 or 8 is supported.")
    reason = b.label(reason)
    with b.transaction(path, True, owner=True) as db:
        ver = db.execute("PRAGMA user_version").fetchone()[0]
        if ver <= target_version:
            raise ValueError(
                f"Company file is already at schema version {ver}."
            )
        if ver >= 9 and target_version <= 8:
            if not force:
                blockers = []
                for tbl, lbl in (
                    ("user_permissions", "granular permission(s)"),
                    ("backup_schedules", "backup schedule(s)"),
                    ("backup_runs", "backup run(s)"),
                    ("migration_runs", "migration run(s)"),
                ):
                    cnt = db.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
                    if cnt:
                        blockers.append(f"{cnt} {lbl}")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v9 safely while v9-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V9_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V9_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=9")
            db.execute("PRAGMA user_version=8")
            ctl.audit(db, "Schema rollback", f"v9 → v8 · {reason}")
            ver = 8
        if ver >= 8 and target_version <= 7:
            if not force:
                blockers = []
                for tbl, lbl in (
                    ("api_keys", "API key(s)"),
                    ("webhook_subscriptions", "webhook subscription(s)"),
                    ("extensions", "extension(s)"),
                    ("custom_fields", "custom field(s)"),
                    ("custom_voucher_forms", "custom voucher form(s)"),
                    ("saved_reports", "saved report(s)"),
                    ("outbound_messages", "outbound message(s)"),
                ):
                    cnt = db.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
                    if cnt:
                        blockers.append(f"{cnt} {lbl}")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v8 safely while v8-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V8_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V8_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=8")
            db.execute("PRAGMA user_version=7")
            ctl.audit(db, "Schema rollback", f"v8 → v7 · {reason}")
            ver = 7
        if ver >= 7 and target_version <= 6:
            if not force:
                blockers = []
                for tbl, lbl in (
                    ("branch_devices", "branch device(s)"),
                    ("sync_outbox", "sync outbox event(s)"),
                    ("sync_inbox", "sync inbox event(s)"),
                    ("sync_conflicts", "sync conflict(s)"),
                    ("closing_checklists", "closing checklist item(s)"),
                    ("review_notes", "review note(s)"),
                ):
                    cnt = db.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
                    if cnt:
                        blockers.append(f"{cnt} {lbl}")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v7 safely while v7-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V7_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V7_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=7")
            db.execute("PRAGMA user_version=6")
            ctl.audit(db, "Schema rollback", f"v7 → v6 · {reason}")
            ver = 6
        if ver >= 6 and target_version <= 5:
            if not force:
                blockers = []
                for tbl, lbl in (
                    ("inward_gst", "inward GST record(s)"),
                    ("gst_advance_adjustments", "partial advance adjustment(s)"),
                    ("tax_challans", "shared tax challan(s)"),
                    ("msme_terms", "MSME term record(s)"),
                ):
                    cnt = db.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
                    if cnt:
                        blockers.append(f"{cnt} {lbl}")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v6 safely while v6-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V6_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V6_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=6")
            db.execute("PRAGMA user_version=5")
            ctl.audit(db, "Schema rollback", f"v6 → v5 · {reason}")
            ver = 5
        if ver >= 5 and target_version <= 4:
            if not force:
                blockers = []
                jw = db.execute("SELECT count(*) FROM jobwork_orders").fetchone()[0]
                if jw:
                    blockers.append(f"{jw} job work order(s)")
                emps = db.execute("SELECT count(*) FROM employees").fetchone()[0]
                if emps:
                    blockers.append(f"{emps} employee record(s)")
                runs = db.execute("SELECT count(*) FROM payroll_runs").fetchone()[0]
                if runs:
                    blockers.append(f"{runs} payroll run(s)")
                settles = db.execute(
                    "SELECT count(*) FROM employee_settlements"
                ).fetchone()[0]
                if settles:
                    blockers.append(f"{settles} final settlement(s)")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v5 safely while v5-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V5_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V5_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=5")
            db.execute("PRAGMA user_version=4")
            ctl.audit(db, "Schema rollback", f"v5 → v4 · {reason}")
            ver = 4
        if ver >= 4 and target_version <= 3:
            if not force:
                blockers = []
                docs = db.execute("SELECT count(*) FROM commercial_docs").fetchone()[0]
                if docs:
                    blockers.append(f"{docs} integrated commercial document(s)")
                addrs = db.execute("SELECT count(*) FROM party_addresses").fetchone()[0]
                if addrs:
                    blockers.append(f"{addrs} party address(es)")
                convs = db.execute("SELECT count(*) FROM unit_conversions").fetchone()[0]
                if convs:
                    blockers.append(f"{convs} unit conversion(s)")
                if blockers:
                    raise ValueError(
                        "Cannot roll back from v4 safely while v4-only data exists: "
                        + "; ".join(blockers)
                        + ". Remove them first or pass force=True."
                    )
            for idx in V4_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V4_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("DELETE FROM schema_migrations WHERE version=4")
            db.execute("PRAGMA user_version=3")
            ctl.audit(db, "Schema rollback", f"v4 → v3 · {reason}")
            ver = 3
        if ver == 3 and target_version == 2:
            if not force:
                blockers = []
                drafts = db.execute(
                    "SELECT count(*) FROM voucher_drafts WHERE status IN ('Draft','Optional','Postdated')"
                ).fetchone()[0]
                if drafts:
                    blockers.append(
                        f"{drafts} unposted draft/optional/postdated voucher(s)"
                    )
                revs = db.execute(
                    "SELECT count(*) FROM auto_reversals WHERE status='Scheduled'"
                ).fetchone()[0]
                if revs:
                    blockers.append(f"{revs} scheduled auto-reversal(s)")
                approvals = db.execute(
                    "SELECT count(*) FROM approval_requests WHERE status='Pending'"
                ).fetchone()[0]
                if approvals:
                    blockers.append(f"{approvals} pending approval request(s)")
                renamed = db.execute(
                    "SELECT count(*) FROM accounts a JOIN ledger_meta m ON m.code=a.code WHERE a.code <> m.name_key"
                ).fetchone()[0]
                if renamed:
                    blockers.append(
                        f"{renamed} renamed ledger(s) whose display name differs from its legacy code"
                    )
                if blockers:
                    raise ValueError(
                        "Cannot roll back safely while v3-only state exists: "
                        + "; ".join(blockers)
                        + ". Post/resolve them first or pass force=True."
                    )

            actor = db.execute("SELECT actor()").fetchone()[0]
            for trg in V3_TRIGGERS_DROP:
                db.execute(f"DROP TRIGGER IF EXISTS {trg}")
            for idx in V3_INDEXES_DROP:
                db.execute(f"DROP INDEX IF EXISTS {idx}")
            for tbl in V3_TABLES_DROP_ORDER:
                db.execute(f"DROP TABLE IF EXISTS {tbl}")
            db.execute("PRAGMA user_version=2")
            db.execute(
                "INSERT INTO events(actor, action, detail) VALUES(?,?,?)",
                (actor, "Schema rollback", f"v{ver} → v{target_version} · {reason}"),
            )

    ctl.verify(path)
    return target_version
