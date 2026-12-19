# Lakeside · The road to independent books

Research baseline · 18 December 2026 · [Apache-2.0](LICENSE) · [Try the first ledger](BOOKS.md)

**Goal.** A business should be able to install Lakeside, bring over existing records, run daily operations, close a year and hand its accountant a complete, inspectable export without needing a Tally installation. Existing customers should also be able to keep using Lakeside as a Tally companion.

**First customer.** An INR service firm with one company, one owner, a bookkeeper and an external accountant. Start with a month of non-tax sample transactions. Add an Indian GST-registered service firm, a distributor, a manufacturer and a multi-branch employer in that order. An accountant signs off on the scope actually tested for each pilot.

**What exists.** The 1.9 desktop app prepares bank and invoice vouchers, compares selected B2B data, schedules entries and helps send XML to Tally. Its local history tells us what Lakeside attempted. It cannot establish a company's balances. Desktop 5.6.1 adds Phase 1 accounting, voucher lifecycle, data integrity and governance on schema v3. Desktop 5.6.2 adds Phase 2 unified commerce on schema v4. Desktop 6.0.0 adds Phases 3 & 4 on schema v6: Job Work Out/In (GST Sec 143 ageing) & E5 production extensions, employee management/attendance/salary revisions, idempotent payroll with payslips/advances/F&F, period/state PF/ESI/PT/TDS with independent `payroll_access`, inward GST/RCM/Sec 17(5)/specific-unit cess, Export/SEZ with payment, partial GST advances, Composition CMP-08, GSTR-1/1A/3B/2B offline JSON & Sec 49/Rule 88A ITC offset, shared TDS/TCS challans, Form 16A/27D PDFs, NSDL/Protean FVU generator/validator, MSME Sec 15/16/43B(h)/Form-1, Schedule III Division I financial statements, signed Form 3CD/MCA Rule 11(g) audit packs, and reversible v6→v5→v4→v3→v2 rollback. Desktop 6.6.0 adds Phases 5 & 6 on schema v8: multi-client CA workspace with reviewer isolation, closing checklists, review notes and delegated approvals; stdlib multi-user server with WAL, per-company locks, bearer sessions, idempotency and optimistic concurrency; branch synchronisation with HMAC-SHA256 signed packages, conflict resolution and consolidated Trial Balance; Developer API v1 ([API.md](API.md)) with read-only `ReportingDriver`, scoped keys, HMAC webhooks and CSV/XML interchange; permissioned declarative extensions (rejecting raw `.tdl`/`.tcp`/binaries) with custom fields, forms, AST-safe report designer and TDL migration helper; and `Ctrl+K`/`Cmd+K` global command palette, dashboard/diagnostics, dark mode, recent companies, interactive sample company and approval-gated messaging with reversible v8→v7→v6→v5→v4→v3→v2 rollback. Tally Connect remains separate with explicit single-destination posting.

## How we measure replacement

Track a workflow by business result, inputs, outputs, exceptions, supported jurisdictions and an executable test. Mark it **planned**, **prototype**, **parallel run** or **verified**. A passing unit test alone earns prototype status. Parallel runs use consented copies. Verified requires matching source evidence, independent accountant review, recovery rehearsal and a reproducible test for discrepancies. Publish the tested scope, version and outstanding exceptions. Never count an unsupported case as zero or silently skip a row.

The comparison includes desktop accounting, TallyPrime Edit Log, relevant Server workflows and connected services. Use public formats and independently implemented screens. Keep interchange available for users with existing Tally installations. Do not require a Tally licence for the local ledger. Keep the product offline-first, keyboard accessible and usable on ordinary Windows, Linux and Mac machines. No AI dependency. Use deterministic templates and explicit review for document capture.

## Stage A · A company can close a month

Compare with [accounting](https://help.tallysolutions.com/tally-prime/accounting/accounting-in-tally-prime/), [financial reports](https://help.tallysolutions.com/tally-prime/accounting-financial-reports/accounting-financial-reports-tally/) and [Edit Log](https://help.tallysolutions.com/tracking-modifications/).

| ID | Deliverable | Acceptance test |
|---|---|---|
| A1 | **Prototype** · Single-company INR file, five account classes, atomic journals, replay protection, reversals and a lock date | Run the sample twice, get four journal entries and ₹9,000 profit. A failed batch leaves no partial records. |
| A2 | Desktop Books mode, separate company picker, local create/open, fiscal settings, visible destination and keyboard navigation | Disconnect Tally. Create two companies, switch and reopen them. No local operation initiates a network request. |
| A3 | Hierarchical chart of accounts, stable master IDs, aliases, archival, opening balances and migration suspense review | Rename a ledger without changing history. Block an opening difference of ₹0.01. |
| A4 | Journal, receipt, payment and contra entry, configurable voucher types and numbering, drafts, copy, optional, postdated and reversing entries | Two simultaneous saves cannot reuse a number. Drafts and future entries stay out of current totals. |
| A5 | Day book, cash book, bank book, account ledger, opening/movement/closing trial balance, P&L, balance sheet and comparative periods | Drill from any reported amount to its source. Verify year boundaries, prior losses, corrections and zero-activity periods. |
| A6 | Dated audit events for master and voucher changes, identity, reason, approval, close and controlled reopening | Reconstruct a prior report after a correction. A clerk cannot unlock a period or approve their own correction. |
| A7 | Consistent backups, integrity check, encrypted archives, recovery codes, versioned migrations and tested rollback | Restore on a clean machine, compare journal and statement totals, recover after disk-full and interrupted upgrades. |
| A8 | One accounting interface for existing bank and invoice plans, explicit Local or Tally destination, source IDs and preview | One statement produces the same signed ledger movements in each test destination. A failed write never falls through to the other destination. |

**First release gate.** Complete a service company's month with an opening entry, sales, expenses, a partial receipt, a correction, a bank reconciliation, a period lock and a clean restore. Include B1–B4 and C1 in this pilot. Do not designate the prototype as the system of record.

## Stage B · Collect, pay and reconcile

**3.0–3.6 prototype** · B1 through B7 map in sequence to releases 3.0 through 3.6, shipped together. [Trade & banking guide](BOOKS.md). B5 uses generic CSV advice, B6 uses normalized payout files and B7 runs only in a local simulator. Live providers, bank-specific payment formats, historical interest schedules and independent review remain open.

References include [banking](https://help.tallysolutions.com/banking/), [reconciliation reports](https://help.tallysolutions.com/bank-recon-reports/) and [bank connections](https://help.tallysolutions.com/bank-connections/).

| ID | Deliverable | Acceptance test |
|---|---|---|
| B1 | Customers, suppliers, multiple addresses, contact details, credit terms, limits, opening bills and advances | Party totals tie to control accounts, including advances and opening references. |
| B2 | Local sales, purchases, credits, debits, returns, fees, discounts and round-off | A partial return changes revenue and outstanding balances exactly once. |
| B3 | Bill-wise allocations, many-to-many settlements, on-account receipts, ageing, interest, statements and reminders | Allocate one receipt to three invoices and reverse one allocation without losing the others. |
| B4 | Import existing bank layouts into local books, split charges, match transfers, record clearance dates, expose unmatched items and closing difference | An internal transfer in two files creates one contra. A late cheque remains outstanding across month-end. |
| B5 | Cheque formats, postdated instruments, deposits, bounce workflows, payment advice and payment-file export | A bounced cheque restores the bill. Re-exporting a file cannot create another payment. |
| B6 | Gateway and marketplace settlement adapters, fees, refunds, withholding, chargebacks, reserve balances | Reconcile an agreed sample from each provider to the bank deposit and remaining receivable. |
| B7 | Optional bank feeds and payment initiation through authorised providers, separate maker and approver, explicit consent and revocation | Simulate unknown payment status, duplicate callbacks and expired credentials. No blind resubmission. |

## Stage C · Run a business and migrate cleanly

**3.7–3.9 prototype** · C1–C3 shipped together. The [Books guide](BOOKS.md) describes the normalized migration files, single-item order workflow and original PDF snapshots. Direct proprietary backup conversion, multi-item orders, stock movements, additional languages and statutory invoicing remain open.

Compare [import formats](https://help.tallysolutions.com/import-data-from-xml-or-json/), [reports](https://help.tallysolutions.com/tally-prime/reports-in-tallyprime/working-with-reports/) and [cost centres](https://help.tallysolutions.com/cost-centres-in-tallyprime-faq/).

| ID | Deliverable | Acceptance test |
|---|---|---|
| C1 | Guided migration via user-exported masters, vouchers and opening items. Offer opening-only and full-history paths. | Reconcile source counts, trial balance by ledger, outstanding items and bank balances. Quarantine unknown types with source references. |
| C2 | Quotations, estimates, sales/purchase orders, delivery and receipt notes, pro forma documents, partial fulfilment and returns | Fulfil one order across two deliveries and three invoices. Cancelling the last invoice leaves the correct open quantity. |
| C3 | Invoice designer, regional number formats, PDF, print, email drafts, bilingual labels, barcode and QR layout | Reprint an old invoice after changing the current template. Original figures and numbering remain intact. |
| C4 | Counter sales, split tenders, refunds, POS shifts, cash drawer and day-end settlement | Cash, card and UPI totals reconcile after a refund and shift handover. |
| C5 | Cost categories, projects, profit centres, allocation classes, budgets, scenarios and variance | Project views reconcile to company P&L. Scenario entries never enter posted books. |
| C6 | Foreign currency documents, dated rates, settlement differences and revaluation | Reconcile one partly paid foreign invoice at three rates with a reversing revaluation. |
| C7 | Cash flow, funds flow, projections, ratios, receivables risk and fixed-asset register with depreciation and disposal | Trace every forecast assumption separately from posted values. Asset roll-forward ties to the ledger. |
| C8 | Financial year close, retained earnings, carry-forward, company split, consolidation and elimination entries | Opening balances match prior close. Cross-company sales eliminate without editing underlying companies. |

**4.0–4.4 prototype** · C4 through C8 cover shift reconciliation, two-project allocations, two-decimal foreign invoices, cash and asset reporting, closed-year openings and two-book comparisons. See the [tested workflows and limitations](BOOKS.md).

## Stage D · India compliance

**6.0.0 offline tax & statutory prototype** · D1–D6 add inward GST/RCM/Sec 17(5)/specific-unit cess, Export/SEZ with payment, partial advance adjustments, Composition CMP-08, offline GSTR-1/1A/3B/2B JSON & Sec 49/Rule 88A ITC offset, shared TDS/TCS challans, certificate PDFs, NSDL/Protean FVU caret export/validator, MSME Sec 15/16/43B(h)/Form-1, Schedule III Division I statements, and signed Form 3CD/MCA Rule 11(g) audit packs. Live portal submission, IRP/e-way bill APIs, digital signing, and CA certification remain open.

**4.7–4.9 prototypes** · D3 covers local GST comparisons and recorded decisions on normalized snapshots. Complete return tables and independent accountant validation remain open. D4 supports simulation and manual external evidence only. Generation, lookup and cancellation through an approved provider still require a sandbox. D5 covers annual rules, linked postings and quarterly working papers for a resident subset. Official file generation, FVU execution and independent period-specific checks remain open.

**4.5–4.6 prototype** · D1 and D2 have partial coverage for accountant-configured rates and outward GST worksheets. Professional validation, complex supply cases and portal work remain open.

Start research alongside A. Use the [GST setup guide](https://help.tallysolutions.com/set-up-gst-details-in-company/), [GST portal GSTR-2B guide](https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm), [7.1 release notes](https://help.tallysolutions.com/tally-prime/release-notes-tally-prime/release-notes-tallyprime-7-1/) and [7.2 release notes](https://help.tallysolutions.com/release-notes-tallyprime-7-2/) for comparison. Freeze the applicable official schemas, effective dates and reviewed test cases separately for each return period. Vendor help alone cannot establish compliance.

| ID | Deliverable | Acceptance test |
|---|---|---|
| D1 | Versioned tax rules, registrations, GSTIN, place of supply, HSN/SAC, inclusive pricing and rounding | Supply dates on either side of a rate change reproduce reviewed invoices. Store rule version and calculation breakdown. |
| D2 | Intra/interstate, reverse charge, exempt and nil supplies, composition, exports, SEZ, advances, credit/debit adjustments and cess | An accountant signs off the invoice, journal, return classification and correction for each supported case. |
| D3 | GSTR-1, 1A, 3B, 2B and IMS workflows, amendments, eligibility review, annual summaries and variance reports | Reconcile book, portal and draft totals by registration and period. No automatic claim from a match. |
| D4 | E-invoice and e-way bill generation, status, cancellation, retry and document storage | Approved sandbox returns a traceable acknowledgement. Recover after timeout without duplicate submission. |
| D5 | TDS and TCS ledgers, thresholds, challans, corrections, certificates, current return formats and validation utilities | Validate each supported period against the applicable official utility and independently reviewed examples. |
| D6 | MSME tracking, statutory audit extracts, applicable Schedule III presentation, edit history export and legacy-period support | Trace disclosures to account groupings. Document unsupported divisions, forms and historical periods. |
| D7 | Optional connected filing, authorisation, review, signing and acknowledgement retention | Keep filing disabled until provider access, professional review, sandbox tests and explicit submission approval are in place. |

## Stage E · Distribution and manufacturing

**5.2–6.0.0** · E1–E6 support warehouse and batch tracking, backdated costing, reservations, partial finish, WIP write-off, cancellation, multi-level MRP, unified multi-item invoices/orders/POS/GST, fractional milli-unit quantities, unit conversions, bulk serial receipt, stock returns, and Job Work Out/In with contractor custody reconciliation and GST Sec 143 ageing alerts. See [Books](BOOKS.md#phase-3--job-work-employees--payroll-5760).

Compare [inventory](https://help.tallysolutions.com/tally/inventory-tally/), [manufacturing](https://help.tallysolutions.com/manufacturing/) and [job work](https://help.tallysolutions.com/tally-prime/inventory/job-work-tally/).

| ID | Deliverable | Acceptance test |
|---|---|---|
| E1 | Items, groups, categories, simple and compound units, variants, barcodes, price lists, tiers and effective dates | A carton purchase and individual-unit sales conserve units and value. |
| E2 | Warehouse and bin transfers, batches, serials, expiry, quarantine and physical counts | Trace a recalled batch from purchase to customers and remaining locations. |
| E3 | Perpetual stock movement, FIFO, weighted average and additional documented valuation methods, landed costs and negative-stock policy | Backdated receipts recalculate affected cost layers and reconcile inventory valuation to control accounts. |
| E4 | Reservations, reorder levels, shortage reports, transit, consignment and third-party custody | Available-to-promise excludes reserved quantities and customer-owned stock. |
| E5 | Bills of material, production orders, consumption, work-in-progress, overheads, scrap, by-products and yields | Reconcile input value and conversion costs to outputs, waste and closing WIP. |
| E6 | Job work in/out, subcontractors, material ageing and returns | Reconcile material held by each contractor through partial returns and losses. |

## Stage F · Payroll and people

**6.0.0 prototype** · F1–F3 add employee groups, shifts, effective-dated salary revisions, FY leave balances, bulk attendance, overtime, piece-rate pay, mid-month proration, idempotent payroll runs with aggregate journals, `fpdf2` payslip PDFs, advances, bank advice CSV, full & final settlements, period/state PF/ESI/PT/TDS calculators & working papers, and independent `payroll_access` permissions. Independent statutory review remains open.

Use [payroll setup](https://help.tallysolutions.com/payroll-setup/) and [payroll features](https://help.tallysolutions.com/tally-prime/payroll/payroll-features-of-tally-erp-tally/) as the workflow baseline.

| ID | Deliverable | Acceptance test |
|---|---|---|
| F1 | Employee records, groups, salary revisions, shifts, leave, attendance, overtime and production pay | Calculate a mid-month joiner across a pay revision and an unpaid absence. |
| F2 | Pay heads, deductions, advances, arrears, bonuses, reimbursements, payslips, bank advice and final settlement | Net pay agrees with payable and bank totals. Re-running cannot duplicate the payroll journal. |
| F3 | Period-specific PF, ESI, professional tax, income tax and supported statutory outputs | Compare each supported state and period to reviewed examples. Restrict payroll visibility independently from ledger access. |

## Stage G · Accountants, collaboration and extensions

References include [TallyPrime Server](https://help.tallysolutions.com/tally-prime-server/), [data synchronisation](https://help.tallysolutions.com/data-exchange-synchronisation/), [connected services](https://help.tallysolutions.com/connected-services-in-tallyprime/) and [integration formats](https://help.tallysolutions.com/getting-started-with-tally-integrations/).

| ID | Deliverable | Acceptance test |
|---|---|---|
| G1 | CA workspace, client switching, closing checklists, review notes, deadlines and delegated approvals | A reviewer sees only assigned companies. Batch work cannot cross a client boundary. |
| G2 | Optional self-hosted multi-user service, roles, session control, conflict detection, backups and monitoring | Concurrent users cannot double-post or overwrite one another. Restore to a second host and compare reports. |
| G3 | Offline branches, durable outbox, event IDs, conflict resolution, remote reports and device revocation | Replay a week of disconnected transactions twice. A conflicting master enters review and balances remain consistent. |
| G4 | Documented JSON API, event subscriptions, CSV/XML adapters, read-only reporting driver and developer examples | Rebuild the sample reports externally. Old clients continue to work across a compatible schema upgrade. |
| G5 | Extension permissions, custom fields, voucher forms, report designer and a migration guide for TDL customisations | Port representative customer workflows with independent code. No promise that arbitrary TDL binaries execute. |
| G6 | Accessibility, keyboard-first search, localisation, assistive technology, print and optional messaging adapters | Complete a day of entries without a mouse. No outbound sharing without a selected recipient and approval. |
| G7 | Long-term support releases, audited dependencies, signed downloads, reproducible build work and public vulnerability reporting | Verify an installer, upgrade and restore offline. Publish remaining platform-specific trust and signing limitations. |

## Stage H · International coverage and continuing parity

Use independently maintained country packs. Start with [GCC VAT](https://help.tallysolutions.com/tally-prime/gcc-vat/masters/), [KSA](https://help.tallysolutions.com/ksa-vat-in-tallyprime/) and [Kenya](https://help.tallysolutions.com/kenya-compliance-etims-vat/). Maintain a public country-by-country coverage list.

| ID | Deliverable | Acceptance test |
|---|---|---|
| H1 | Currency precision, local calendars, address rules, languages, translated documents and right-to-left layout | Reproduce a reviewed bilingual invoice and local statements without changing INR books. |
| H2 | Regional VAT, e-invoice and reporting packs, one jurisdiction at a time | Local practitioner sign-off, regulator test cases, provider checks and independent versioning before each claim. |
| H3 | Ongoing parity reviews against documented releases and customer workflows | Publish every gap, unsupported integration, workaround and regression test. Revisit the matrix quarterly and on statutory changes. |

## Engineering decisions and release gates

- **Preserve the bridge.** Keep 1.x supported. Add a separate Books preview before any cutover. No dual writes by default. Source import fingerprints, document IDs and payment provider IDs have different meanings.
- **Storage.** Start with one local SQLite file per company. Store amounts as integer minor units. Use decimal quantities and rates, explicit rounding and deterministic ordering. Before real data, version the schema, normalise journal lines, add immutable account IDs and authenticated audit events. Never share a SQLite file through a synchronised drive for multi-user writes.
- **Testing.** Use invented fixtures only. Include Indian date and number formats, repeated headers, duplicate IDs, reversals, leap days, concurrent posting, power loss, restores, unsupported fields and large ledgers. Target a ledger lookup under one second for 100,000 entries on a documented 8 GB reference machine. Measure before claiming it.
- **Deployment.** No loss of desktop functionality when the network goes away. Queue only operations whose provider semantics allow safe retries. A provider contract or credential may be needed for live banking, messaging and filing. Keep file workflows available.
- **Pilot migration.** Import into a fresh file, freeze a source export, compare by month and ledger, run two complete closes in parallel, explain every difference and rehearse rollback. Keep the original read-only archive. Stop cutover on unresolved differences.
- **Community.** Each feature proposal includes a user example, expected journal, report impact, migration path, safety cases and tests. Accept third-party adapters only with compatible licences and sanitised fixtures. Keep fixes and migration/export tooling available to every user.

## Next six development cycles

These are proposed work packages, not delivery dates. Staff the first pilot with desktop and ledger engineering, test automation and a practising accountant. Bring in tax, payroll, manufacturing and security reviewers before their respective pilots.

1. Build the Books picker and make the sample month reproducible in the desktop UI. Verify offline startup and company separation.
2. Add stable account IDs, chart import, opening balances, account drill-down and individual ledger statements.
3. Implement keyboard voucher entry, drafts, approvals, corrections and the local destination for bank statements.
4. Add invoice and settlement subledgers. Prove the ₹4,000 outstanding balance in the sample by invoice and customer.
5. Deliver reconciliation, period reporting, signed audit exports and backup/restore tests. Benchmark a large synthetic company.
6. Run a supervised migration and two month-end comparisons. Publish the gap report and decide whether to expand the pilot.

The service-business pilot is the first useful independent product. Full coverage is a multi-year programme with recurring maintenance, particularly for tax changes and external integrations.
