# Prototype MVP release and course follow-up checklist

## Implemented and locally verified

- [x] Core FR01–FR16 application workflows with location arithmetic and role/store boundaries.
- [x] Locked Python 3.12 environment and initial Alembic migration.
- [x] Fictional seed, original fixture art and reconciliation command.
- [x] SQLite and PostgreSQL tests including concurrent updates and rollback.
- [x] Browser workflows and synthetic QR video decoding; manual fallback.
- [x] Actual interface screenshots and report source/build script.
- [x] Render Blueprint with PostgreSQL, durable media path and CI-based deploy trigger.
- [x] Documentation, AI disclosure and retained third-party notices.
- [x] One-command local MVP launcher; existing records retained; setup/reconciliation check passed.

## MVP release evidence

- [x] Fresh tracked-source install, seed, reconcile and two-worker Gunicorn startup rehearsal.
- [x] Public GitHub repository created; page and raw README verified without credentials: https://github.com/Raajp10/stocksense
- [x] Hosted GitHub Actions succeeds for published implementation: run 40745866259; expanded suite is included in the subsequent release push.
- [x] Report PDF generated and inspected (25 pages): >=20 pages, six chapters, diagrams, actual tests/screenshots and repository URL.

## Beyond the local MVP: deployment and course participation

- Deferred by the prototype MVP scope: connect Render, review pricing and choose resources.
- Deferred: deploy Flask/PostgreSQL service and verify health plus owner/staff flows.
- Deferred: verify hosted media persistence after restart/redeploy.
- [ ] Test physical QR camera on actual demonstration device, lighting and denied permission.
- [ ] Rehearse code explanation/modification: reorder formula, permission check, transaction and stale counts.
- [ ] Confirm BrightSpace demonstration time and final deadline timezone.
- [ ] Attend December 9 demonstration in CLO 363.
- [ ] Submit final PDF and direct public repository URL to BrightSpace by December 13, 11:59 p.m.

Future dates are obligations, not tasks an automated implementation can certify in advance. Supplier email drafts, PDF purchase orders and manufacturer barcodes are implemented. Partial purchase-order receipts and expiry/lot tracking remain outside the current MVP.

## October 29 expanded release

- [x] Receipt/photo/PDF/CSV/email extraction, editable supplier/product review, source/order traceability, duplicate checks and atomic all-line receipt.
- [x] Multi-product/location stock reviews, assignment, blind counts, progress, baseline refresh, variance approval, recount, cancellation and archival guards.
- [x] Visual category/card UI, working action controls, reachable sidebar and owner-only record restoration.
- [x] 95 local tests; PostgreSQL 84-case suite; fresh-install rehearsal and stock reconciliation.
- [x] Hosted expanded-workflow CI passed: run 40989654598.
- [x] Updated 25-page report, actual screenshots, README and private-upload handling.

## Ask StockSense expansion — November 23

- [x] Owner-only assistant with stock, locations, reorder explanations, depletion estimates and calendar sales rankings.
- [x] Local Ollama interpretation verified using the existing `llama3.2:latest` model; no model weights included in the repository.
- [x] Gemini adapter and citation-checked RAG implemented, with live Gemini inference verified on the demo machine; private credentials stay in the local environment.
- [x] Validated tool arguments, fixed provider endpoints, authenticated store scoping, no SQL/mutation tools, labeled fallback and escaped responses.
- [x] Browser examples, follow-up dates, conversation reset, mobile layout and no-stock-write checks.

## December 7 live-demo verification

- [x] Citation-checked RAG for broader store questions, exact numerical analytics, source links and explicit unsupported-answer handling.
- [x] Integrated barcode, bill, till-sales, waste, money-dashboard and purchase-order workflows.
- [x] Greetings, missing-space low-stock questions and inventory-ledger history. Historical low-stock uses current configured thresholds; no saved threshold history is claimed.
- [x] Published CI run 47882767331 passed service, PostgreSQL, browser, migration and reconciliation checks. Subsequent fixes receive a new CI run.
- Remaining demo preparation: test the actual camera/device and rehearse with the owner/staff accounts.
- Known product limits: OCR always requires review; no guarantee for arbitrary bill layouts; historical inventory follows recorded movement timestamps; no ML demand forecasting, external mailbox sync, batch expiry tracking or automatic order sending.
