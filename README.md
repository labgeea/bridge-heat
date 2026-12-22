# BridgeHeat — 1.1.3 review/testing candidate
**December 20, 2026. NOT PRODUCTION-READY.** Use isolated synthetic tests only. This is a separate revision of 1.1.2. No research server was contacted, no participant data was used, and no repository push or deployment was performed.

## Changes from 1.1.2
- Capture a snapshot of currently eligible, explicitly selected registered sensors, including registry identity, device/config linkage, class and unit. Unregistered sensors and entries without a platform/unique ID are now excluded. This is intentionally conservative and may exclude valid sensors; verify the target entities in HA.
- Recheck the snapshot before the local history read, after it, before compression and each application-level HTTP send/retry, and after the final chunk. If any originally eligible entity changes identity or becomes ineligible at a check, abort the whole pending upload. New eligible IDs do not expand the existing snapshot. Keep the previous configuration-revocation gate.
- Restrict base URLs to HTTPS with a conventional ASCII hostname or IP, optional valid port and simple path. Reject userinfo, empty or nonempty query/fragment delimiters, control characters, backslashes, ambiguous dot segments, encoded paths and other unsupported forms. Preserve ordinary host/path routing and build paths from parsed URL components. Reject invalid acknowledgement IDs at the API boundary. This is not a project destination allowlist.
- When an upload is cancelled, report cancellation (and possible unknown server acceptance if it had entered the upload phase); propagate cancellation and release the upload lock. Preserve disabled status if revoked.
- Recheck eligibility before processing a new remote request after polling. Final status of an already acknowledged request may still be sent unless the entire integration is revoked. This preserves the existing acknowledgement behavior.
- Update manifest and both English configuration string files. No API schema, route name, timing, chunk size, permission defaults, database schema, platform lifecycle or service registration changes.
- Retain all 63 previous offline regression tests, adapting mock interfaces and registered-sensor fixture to the tightened authorization contract. Add 24 targeted offline tests.

## Architecture
- `models.py` — settings, endpoint/selection validation, upload result.
- `config_flow.py` — settings UI; uses shared validation helper.
- `__init__.py` — HA lifecycle, admin-only action registration, device/location and coordinator creation, options reload/unload revocation.
- `collector.py` — explicitly selected registry-eligible environmental entities; authorization snapshot and read-only 24h Recorder collection.
- `coordinator.py` — serialized collection/uploads, optional timers/polling, status, snapshot check closure.
- `uploader.py` — HTTPS API client, required synchronous per-data-send authorization callback, gzip chunks, bounded retries and no redirects.
- `sensor.py` — local status entity; `const.py` — common constants.

### Preserved safeguards and API contract
Sharing, category permissions, entity allowlist and automatic mode remain explicit opt-in. Manual upload uses HA's admin registration helper. Changed endpoint cannot automatically carry old saved credentials. Recorder access uses parameterized queries and read-only SQLite; rows are class/unit filtered; arbitrary attributes excluded. API request format is unchanged: `/env` gzip JSON containing samples, device_id, location; per sample location/entity/attributes/state/time; `/pending-uploads` and `/acknowledge-upload/{id}`; X-API-Key, 1500 samples/chunk; UTC whole-second strings; 24-hour lookback. HTTP 200/201 still interpreted as successful per current assumptions. Remote result cache remains in memory. Normal automatic cadence remains 1–6 hours with 60s polling when enabled.

## Offline test evidence
```bash
python -m unittest discover -s tests -v
```
87 tests: 63 retained + 24 new. SQLite, gzip, URL parsing and real client/collector/coordinator code are exercised using synthetic fixtures; Home Assistant and HTTP are mocked. See test-results.txt. Real HA SDK/UI, actual authorization enforcement, real TLS, actual device data and server acceptance were NOT tested. Local syntax checks and a limited credential scan found no exact match of the known historical key, no nonempty credential-named hardcoded literals or explicit TLS bypass in production Python inspected. Not a comprehensive secret scanner or evidence of credential revocation.

## Remaining limitations and release gates
- The new snapshot checks are per operation, not continuous observation or durable consent binding. A disable/re-enable or replacement/reversion between checks may not be detected. Already initiated HTTP requests cannot be recalled. A reused ID before a new snapshot and historical identity provenance remain unresolved. Actual HA registry API/version and option listener behavior require testing. Nonregistered template sensors do not qualify under this candidate. Confirm the selected entities can be registered and that this conservative change fits the study.
- No consent or enrollment time is persisted; initial 24h history could predate consent. Confirm protocol and re-enrollment/replacement rules.
- HTTPS validation does NOT restrict destination to Sinai-approved infrastructure. Obtain approved host/port/base path and limit credentials. Confirm old key is rotated. Do not commit prior secret-bearing copies or real configuration backups.
- Location, MAC-derived device ID, descriptive entities, timestamps and poll query parameters are preserved for compatibility. Confirm authorization, logging and retention with study team; discuss pseudonymous/minimized data.
- Actual accepted counts, deduplication across overlapping windows/retries/restart, response/schema and timestamp precision are unverified. Measurement plausibility validation, poll/sample resource limits and 14-day retention/backfill remain pending policy/API decisions.
- Confirm legitimate endpoint path satisfies new conservative URL restrictions. Do not weaken protections to accommodate an unexplained endpoint.
- No security certification or promise of zero defects. Independent human security/privacy review required.

## Isolated test plan
1. Back up the test HA config; verify version compatibility and use only synthetic registered sensors, nonparticipant coordinates/identifiers, sharing disabled initially. Install custom_components/bridge_heat on a disposable HA instance. Check actual options UI, load/unload, and admin/non-admin service authorization.
2. Verify selected sensor presence, registry identity, category/unit, SQLite schema and expected sample counts with network blocked. Test removal, disable, reassignment, options change and cancellation.
3. Ask Naim for exact approved nonproduction endpoint, newly issued limited test credential and response/field contract. Confirm protocol and approvals. With automatic scheduling/polling disabled, run one admin manual synthetic upload and reconcile received records. Verify no redirects and certificate validation with an approved TLS test setup.
4. Test mid-collection and multi-chunk revocation, timeouts/retry/partial acceptance, deduplication and final ack semantics. Only enable automatic mode if explicitly cleared; disable it after test.
5. Push candidate only to a mutually agreed review/testing branch after human QC and secret scan. No default branch merge or deployment before required approvals.
