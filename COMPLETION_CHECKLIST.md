# Lakeside completion checklist after 5.6.0

Source snapshot 61cc650 · [Roadmap](ROADMAP.md) · [Books guide](BOOKS.md) · [Tally Connect](README.md)

These 49 rows track open scope or missing verification evidence. A box is open even where code exists if the full result has not been independently verified. The labels are suggested next actions, not estimates of effort. The acceptance examples come from the roadmap. Record tested version, evidence, exceptions and reviewer before closing a row.

## First milestone — one service company closes two months

- [ ] Freeze a source export, keep the original read-only and migrate a copy into a fresh file.
- [ ] Run openings, sales, expenses, a partial receipt, a correction, bank reconciliation, a lock and a restore. Compare both month-end closes by ledger, open bill and bank.
- [ ] Validate posting and duplicate handling in a disposable real TallyPrime company. Include late headers, Indian dates, missing ledgers, incomplete replies and an interrupted retry.
- [ ] Require zero unexplained differences, a successful rollback rehearsal and an independent accountant review before switching the source of record.

## Engineering and release checks

- [ ] Normalize journal lines, maintain versioned migrations and stable master identifiers, and review access to unencrypted working files.
- [ ] Test concurrent postings, power loss, failed migrations, missing fields, repeated headers, duplicated IDs, leap dates and clean-machine restores.
- [ ] Measure ledger lookup on 100,000 entries on a documented 8 GB machine. Target under one second. Benchmark inventory replay separately.
- [ ] Keep offline file workflows usable, test live upgrades and rollback on every supported platform and document signing limitations.
- [ ] Publish a supported-workflow matrix, reproducible test cases, contribution guidance, licensing checks and known gaps.

## Stage A · A company can close a month

- [ ] **A1 · Verify** — Prove atomic posting, replay protection and corrections across interruptions and concurrent saves.
  - Acceptance test — Run the sample twice, get four journal entries and ₹9,000 profit. A failed batch leaves no partial records.

- [ ] **A2 · Extend** — Finish keyboard navigation, fiscal settings and offline company switching. Test that a company change never carries the previous destination over.
  - Acceptance test — Disconnect Tally. Create two companies, switch and reopen them. No local operation initiates a network request.

- [ ] **A3 · Extend** — Use permanent IDs independent of names. Add aliases, safe renaming, archival and review of opening suspense balances.
  - Acceptance test — Rename a ledger without changing history. Block an opening difference of ₹0.01.

- [ ] **A4 · Extend** — Add configurable voucher types and numbering series, drafts, duplication, optional vouchers and scheduled posting and reversal beyond cheque and FX workflows.
  - Acceptance test — Two simultaneous saves cannot reuse a number. Drafts and future entries stay out of current totals.

- [ ] **A5 · Extend** — Complete comparative periods and drill-down from every total to vouchers and source documents. Check prior losses and empty periods.
  - Acceptance test — Drill from any reported amount to its source. Verify year boundaries, prior losses, corrections and zero-activity periods.

- [ ] **A6 · Extend** — Record authenticated changes and reasons, require independent approval for sensitive corrections and export signed history.
  - Acceptance test — Reconstruct a prior report after a correction. A clerk cannot unlock a period or approve their own correction.

- [ ] **A7 · Extend** — Add recovery codes and reversible schema upgrades. Rehearse restoration after corruption, interruption and insufficient disk space.
  - Acceptance test — Restore on a clean machine, compare journal and statement totals, recover after disk-full and interrupted upgrades.

- [ ] **A8 · Integrate** — Share a preview and source IDs across Books and Tally Connect. Choose a single destination and never retry against another company or system.
  - Acceptance test — One statement produces the same signed ledger movements in each test destination. A failed write never falls through to the other destination.

## Stage B · Collect, pay and reconcile

- [ ] **B1 · Extend** — Support multiple party addresses and reconcile advances, opening bills, limits and party totals.
  - Acceptance test — Party totals tie to control accounts, including advances and opening references.

- [ ] **B2 · Integrate** — Tie credit and debit notes, fees, discounts, partial returns, tax and inventory to the original document and bill.
  - Acceptance test — A partial return changes revenue and outstanding balances exactly once.

- [ ] **B3 · Extend** — Reconstruct interest from dated principal and allocation history. Verify partial settlements, ageing and reversals against statements.
  - Acceptance test — Allocate one receipt to three invoices and reverse one allocation without losing the others.

- [ ] **B4 · Verify** — Expand real statement fixtures and test transfers, charges, stale matches and uncleared items across periods. Verify reconciliation against bank closing balances.
  - Acceptance test — An internal transfer in two files creates one contra. A late cheque remains outstanding across month-end.

- [ ] **B5 · Extend** — Add bank-specific cheque layouts, advice and payment files. Verify bounce recovery and safe repeated exports.
  - Acceptance test — A bounced cheque restores the bill. Re-exporting a file cannot create another payment.

- [ ] **B6 · Integrate** — Add provider-specific marketplace and gateway imports. Track reserve releases, withholding, refunds and chargebacks through settlement.
  - Acceptance test — Reconcile an agreed sample from each provider to the bank deposit and remaining receivable.

- [ ] **B7 · External** — Replace simulated feeds and payment instructions with approved provider integrations. Test consent, expiry, revocation, separate approval, duplicate callbacks and timeouts.
  - Acceptance test — Simulate unknown payment status, duplicate callbacks and expired credentials. No blind resubmission.

## Stage C · Run a business and migrate cleanly

- [ ] **C1 · Extend** — Add import adapters for user-exported masters and history, including custom subgroups, clearance, invoices, tax and stock. Quarantine exceptions and compare each month. Document unsupported proprietary backups.
  - Acceptance test — Reconcile source counts, trial balance by ledger, outstanding items and bank balances. Quarantine unknown types with source references.

- [ ] **C2 · Integrate** — Support multi-line orders, partial fulfilment, returns and cancellation across stock, invoicing and accounting.
  - Acceptance test — Fulfil one order across two deliveries and three invoices. Cancelling the last invoice leaves the correct open quantity.

- [ ] **C3 · Extend** — Expand invoice layouts, regional formats and languages. Tie invoice versions, statutory fields, barcode and QR output to original documents.
  - Acceptance test — Reprint an old invoice after changing the current template. Original figures and numbering remain intact.

- [ ] **C4 · Integrate** — Make POS sales and refunds update lots, tax and the ledger once. Verify shift handovers against each tender.
  - Acceptance test — Cash, card and UPI totals reconcile after a refund and shift handover.

- [ ] **C5 · Extend** — Go beyond two-project splits. Reconcile allocation classes, cost categories, budgets and scenarios with profit by period.
  - Acceptance test — Project views reconcile to company P&L. Scenario entries never enter posted books.

- [ ] **C6 · Extend** — Support more currency precisions and foreign-currency documents. Check settlement and reversal around year close.
  - Acceptance test — Reconcile one partly paid foreign invoice at three rates with a reversing revaluation.

- [ ] **C7 · Extend** — Broaden ratios, risk and cash-flow reporting. Reconcile assets, depreciation methods and disposal history to ledger balances.
  - Acceptance test — Trace every forecast assumption separately from posted values. Asset roll-forward ties to the ledger.

- [ ] **C8 · Extend** — Carry open registers and original dates into split companies, including stock and WIP. Expand beyond two companies and one elimination to group ownership, translation and consolidation.
  - Acceptance test — Opening balances match prior close. Cross-company sales eliminate without editing underlying companies.

## Stage D · India compliance

- [ ] **D1 · External** — Version tax configuration and source evidence by effective date. Validate registration changes, classification, rounding and rate changes independently.
  - Acceptance test — Supply dates on either side of a rate change reproduce reviewed invoices. Store rule version and calculation breakdown.

- [ ] **D2 · Extend** — Complete inward tax, special timing, specific-unit cess, partial advances, composition liability, reverse charge and paid-tax export cases.
  - Acceptance test — An accountant signs off the invoice, journal, return classification and correction for each supported case.

- [ ] **D3 · Extend** — Complete GST return tables, input-credit and payment calculations, earlier amendments and annual reports. Support official export formats alongside normalized CSV.
  - Acceptance test — Reconcile book, portal and draft totals by registration and period. No automatic claim from a match.

- [ ] **D4 · External** — Connect an approved e-invoice and e-way bill provider. Generate, check, cancel and retain official responses. Resolve uncertain outcomes before retrying.
  - Acceptance test — Approved sandbox returns a traceable acknowledgement. Recover after timeout without duplicate submission.

- [ ] **D5 · External** — Extend TDS/TCS beyond the current subset, including shared challans, corrections and certificates. Generate official files and test applicable preparation and validation utilities.
  - Acceptance test — Validate each supported period against the applicable official utility and independently reviewed examples.

- [ ] **D6 · External** — Complete MSME deadlines, interest and disputes. Expand the Division I worksheet to reviewed disclosures and other applicable divisions. Validate legacy periods and audit extracts.
  - Acceptance test — Trace disclosures to account groupings. Document unsupported divisions, forms and historical periods.

- [ ] **D7 · External** — Connect filing, signing and status lookup. Verify independent approval, explicit consent and acknowledgements. Keep submission disabled until provider and professional checks pass.
  - Acceptance test — Keep filing disabled until provider access, professional review, sandbox tests and explicit submission approval are in place.

## Stage E · Distribution and manufacturing

- [ ] **E1 · Extend** — Support fractional quantities and conversions, item revisions and additional price cases. Confirm historical rates and quantities are preserved.
  - Acceptance test — A carton purchase and individual-unit sales conserve units and value.

- [ ] **E2 · Extend** — Add bulk serial entry, stock returns and traceable corrections. Verify recalls across transit, expiry, quarantine and transfers.
  - Acceptance test — Trace a recalled batch from purchase to customers and remaining locations.

- [ ] **E3 · Verify** — Stress-test costing with backdated receipts, landed costs, corrections, locked periods and long movement histories. Compare every valuation with control accounts.
  - Acceptance test — Backdated receipts recalculate affected cost layers and reconcile inventory valuation to control accounts.

- [ ] **E4 · Integrate** — Link reservations to orders, fulfilment and replenishment. Reconcile consignment, third-party custody and stock in transit.
  - Acceptance test — Available-to-promise excludes reserved quantities and customer-owned stock.

- [ ] **E5 · Extend** — Add staged production, partial completion, cancellation, complete write-offs and planning across recipes. Test cost allocation through multiple outputs.
  - Acceptance test — Reconcile input value and conversion costs to outputs, waste and closing WIP.

- [ ] **E6 · Build** — Track job work sent and received, subcontractors, material ageing, partial returns, losses and contractor balances.
  - Acceptance test — Reconcile material held by each contractor through partial returns and losses.

## Stage F · Payroll and people

- [ ] **F1 · Build** — Build employee records, groups, shifts, attendance, leave, overtime, production pay and effective-dated salary revisions.
  - Acceptance test — Calculate a mid-month joiner across a pay revision and an unpaid absence.

- [ ] **F2 · Build** — Build payroll, pay heads, deductions, bonuses, reimbursements, advances, arrears, payslips, payment advice and final settlement.
  - Acceptance test — Net pay agrees with payable and bank totals. Re-running cannot duplicate the payroll journal.

- [ ] **F3 · Build** — Add restricted payroll access, period-specific PF, ESI, professional and income tax and reviewed statutory files.
  - Acceptance test — Compare each supported state and period to reviewed examples. Restrict payroll visibility independently from ledger access.

## Stage G · Accountants, collaboration and extensions

- [ ] **G1 · Build** — Create an accountant workspace for assigned clients, deadlines, review notes, closing checklists and delegated approvals.
  - Acceptance test — A reviewer sees only assigned companies. Batch work cannot cross a client boundary.

- [ ] **G2 · Build** — Provide an optional self-hosted service for concurrent users with sessions, permissions, conflict detection, monitoring and host recovery.
  - Acceptance test — Concurrent users cannot double-post or overwrite one another. Restore to a second host and compare reports.

- [ ] **G3 · Build** — Sync offline branches using durable queues and unique events. Include conflict review, remote reports and device revocation.
  - Acceptance test — Replay a week of disconnected transactions twice. A conflicting master enters review and balances remain consistent.

- [ ] **G4 · Build** — Publish a versioned JSON API, events, CSV and XML adapters, a reporting driver and developer examples.
  - Acceptance test — Rebuild the sample reports externally. Old clients continue to work across a compatible schema upgrade.

- [ ] **G5 · Build** — Offer permissioned extensions, custom fields, voucher forms and a report designer. Document how to port TDL workflows without relying on proprietary binaries.
  - Acceptance test — Port representative customer workflows with independent code. No promise that arbitrary TDL binaries execute.

- [ ] **G6 · Extend** — Finish keyboard-first search, accessibility, localization, printing and optional messaging with recipient approval.
  - Acceptance test — Complete a day of entries without a mouse. No outbound sharing without a selected recipient and approval.

- [ ] **G7 · Extend** — Sign downloads, notarize Mac packages, audit dependencies, provide reproducible build instructions and establish long-term support and vulnerability reporting.
  - Acceptance test — Verify an installer, upgrade and restore offline. Publish remaining platform-specific trust and signing limitations.

## Stage H · International coverage and continuing parity

- [ ] **H1 · Build** — Add local currency precision, calendars, address rules, translations, regional documents and right-to-left layout.
  - Acceptance test — Reproduce a reviewed bilingual invoice and local statements without changing INR books.

- [ ] **H2 · Build** — Develop and validate separate country packs for regional VAT, e-invoicing and reporting, beginning with GCC, Saudi Arabia and Kenya.
  - Acceptance test — Local practitioner sign-off, regulator test cases, provider checks and independent versioning before each claim.

- [ ] **H3 · Ongoing** — Maintain a public feature matrix by release and country. Recheck gaps, workarounds and regressions quarterly and on regulatory changes.
  - Acceptance test — Publish every gap, unsupported integration, workaround and regression test. Revisit the matrix quarterly and on statutory changes.
