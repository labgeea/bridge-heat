# BridgeHeat — 1.1.4 API-alignment review/testing candidate

**December 23, 2026 — NOT PRODUCTION-READY.** Separate revision of the saved 1.1.3 candidate, based on the supplied developer comments (`KariQuestions.docx`) and `TELEMETRY_DEVICE_API.md` (BH-DOC-API-001). Those source documents are not redistributed in this package. The current GitHub branch was not retrieved, changed or pushed. No production server, participant data or real credentials were used. Review any differences between this archive and the actual testing branch before copying files.

## What changed since 1.1.3

| Area | 1.1.4 |
| --- | --- |
| Upload receipt | Accept documented HTTP 201 with JSON integer, nonnegative `stored` and `skipped` counters summing to the submitted chunk size. No inference that all submitted samples were stored. Invalid or missing receipt stops further uploads without retrying that success. |
| Diagnostics | Status entity retains `samples` (collected), adds `server_confirmed_stored`, `server_reported_skipped` and `server_acceptance_uncertain`. Partial confirmed counters are preserved. Timeout/transport/5xx or unverified success may have stored data; later receipts do not establish what earlier attempts stored. Cancellation can leave server acceptance unknown. |
| Timestamp | Integer Unix epoch seconds (floor fractional seconds) instead of an ambiguous timezone-free string, consistent with the supplied API. |
| Location | Separate **off-by-default** opt-in for configured HA latitude/longitude. With no opt-in or invalid coordinates, omit location from top-level/sample payload and polling query. |
| Friendly names | Separate **off-by-default** opt-in for current selected-sensor friendly names, captured during the existing registry authorization snapshot. Exclude old/historical friendly names and arbitrary metadata; abort a pending upload if the opted-in label changes during checked operations. Values must be nonempty, bounded to 255 characters and free of ASCII control characters. |
| Pending requests | Require valid nonempty device ID to poll, valid integer response count, positive integer request ID, pending status and matching device ID (or explicitly authorized matching legacy location). Ignore malformed or differently targeted requests. |
| Acknowledgement | Require documented HTTP 200 with matching numeric request ID and returned status. Retry a known, unconfirmed final status directly on the next authorized poll, even if the request is no longer listed as pending; never repeat the completed data upload merely to retry that final status. Memory-only bounded cache. |
| UI / manifest | Integration version 1.1.4. English setup/options text identifies API base path and new opt-ins; retains HA's entity selector. Actual name/label rendering and controls require local HA testing. |

Other 1.1.3 safeguards are preserved: affirmative sharing, category consent and explicit registered entity allowlist; default manual-only mode; per-operation registry identity checks; read-only parameterized SQLite; HTTPS and no redirects; no automatic reuse of saved key for a changed endpoint; admin-only manual service; revoked configuration cannot start new requests. No added HA helper imports, packages, service endpoints or DB migrations. Schedule (1–6h) and 60s polling, 24h lookback and 1500-sample chunks unchanged.

## Configuration and API

- Enter the team-approved full HTTPS API base, e.g. `https://approved.example.test/api/v1` (synthetic placeholder). The client appends `/env`, `/pending-uploads` and `/acknowledge-upload/{id}`. Do not use a production key or host for isolated tests. Base URL syntax validation is not a project destination allowlist and does not enforce the API-path suffix.
- The upload body remains gzip JSON with `samples` and `device_id`, plus opt-in `location`; each sample has `entity`, `state`, `time`, allowlisted `attributes` and optional `location`. Authentication uses the documented `X-API-Key` header.
- Location/name flags are false for existing options missing the flags. They are intentionally not silently enabled on upgrade. Confirm with research team before any actual participant use. Existing stored location may be set to null by backend device-registry synchronization on a location-omitting poll, and legacy location-only requests will no longer match when sharing is off. Confirm dashboard/enrollment expectations. No backend deletion is implied by local opt-out.
- The stored counter represents the sum of *verified response* stored values, not necessarily the total physically persisted across lost/retried responses. Skipped may mean duplicate or invalid timestamp; the server does not distinguish. All-skipped with a valid receipt means processed, not new storage. `last_upload` means last fully receipt-verified operation, not last new database insertion. A confirmed final status means the operation was processed per the receipt contract, not that every sample was inserted or that prior attempts are fully reconciled.

## Verification

`python -m unittest discover -s tests -v`

116 offline tests (87 preceding regression tests, with changed-contract mock responses / assertions updated, and 29 new tests). See `test-results.txt`. Tests exercise real SQLite and gzip plus Python integration logic against synthetic HA and HTTP mocks. Syntax/JSON/ZIP structure checks. No live Home Assistant, real TLS, real backend or actual participant data validation.

## Release gates and known limitations

- Validate Home Assistant Core version and actual config flow, options reload/unload, admin service, entity registry and real label presentation against a disposable instance. Collector assumes standard SQLite Recorder database/schema and skips unregistered or diagnostic sensors; confirm study sensor compatibility. Snapshot checks are per operation, not continuous or durable consent binding; already initiated requests cannot be recalled. Historical identity reuse and consent-time boundaries are still unresolved (lookback may include pre-consent observations).
- Obtain the exact approved staging URL, newly issued limited test key, and express permission to submit synthetic samples. Spec says shared key allows any holder to submit as any device ID. No setup handshake, per-device key, server-side destination allowlist, rate-limit guarantee or authorization hardening was added. Confirm previous credential rotation, project-approved destinations and pseudonymous identity policy before rollout. MAC-derived device ID, descriptive entity IDs and timestamps remain potentially identifying.
- Confirm new location defaults, label opt-in and numeric timestamp acceptance / dashboard deduplication (second precision may collapse subsecond readings). Reconcile actual database rows and counts using the test endpoint. Confirm whether labels, coordinates or other data should be included under the consent protocol.
- Final-status retry is limited to in-memory results and the next authorized automatic poll. If the initial acknowledgement is processed but its response is lost, the request may become stranded before data upload. Restart, unload, cache eviction, reassignment or a server-side status change require coordinated recovery; repeated final ack may update timestamps. No durable recovery or backend authorization change. Do not enable automatic mode until team validates request lifecycle.
- No measurement plausibility validation, historical backfill/retention changes, or comprehensive security certification. An independent human review and team authorization are required.

## Isolated test plan

1. Preserve the 1.1.3 archive and Git testing branch; compare candidate to the actual branch. Create a disposable HA config with synthetic registered sensors and nonparticipant data. Keep sharing and automatic mode disabled initially. Never commit actual keys or configuration backups.
2. Install only the `custom_components/bridge_heat` directory into the disposable HA configuration. Restart HA and verify UI, options, admin/non-admin service permissions and eligibility. Check synthetic history with networking blocked; verify opt-ins, disable/reload and cancellation.
3. Once explicitly authorized, use a team-approved staging endpoint + limited test key and a manual synthetic upload. Confirm exact path, HTTPS certificate, payload, Unix timestamps, expected receipt, stored/skipped counts, labels and location omission/inclusion. Test duplicates and malformed receipts.
4. With approval, enable automatic mode on test instance; verify request targeting, ack lifecycle, failed final ack recovery, retries, partial receipts and revocation. Disable automatic mode afterward.
5. Only push to agreed testing branch after peer code review; no main merge, production deployment or real participant data until release gates are met.
