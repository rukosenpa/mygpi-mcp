# MyGPI MCP server (`mygpi-mcp` v1)

MCP (stdio) wrapper around MyGPI's private portal API (`https://mgapi.mygpi.ge/api`),
recovered in `../live-api.md`. 42 tools: reads for policies/payments/claims/bookings/
expenses/referrals/appeals/communications/documents, plus guarded writes for booking,
attachment upload and reimbursement.

Packaged with PEP 621 (`pyproject.toml`): `mygpi-mcp` (server) and `mygpi-auth` (CLI)
entry points in `~/.hermes/venvs/mygpi-mcp/bin/`. `server.py` in this directory is a
compatibility shim (`from mygpi_mcp.server import main, mcp`) so `python server.py`
and existing config pointers keep working.

## Safety Contract

* **Writes require `confirm=true` + echoed redacted summary.** Every write tool
  (`reserve_slot`, `confirm_booking`, `cancel_booking`, `upload_attachment`,
  `submit_claim`) returns `{"dry_run": true, "request": {...}}` unless the caller
  passes `confirm=true`, and the echoed request is scrubbed (see below). Nothing is
  sent on a dry-run — not even an auth/token request.
* `upload_attachment` is guarded the same way: the file must exist, its size and
  guessed MIME type are reported in the dry-run preview, and file bytes are only
  read after `confirm=true`. `upload_attachment` and `submit_claim` send
  `x-source-id: 1` on the real request, matching the portal (`WRITE_HEADERS`).
* `submit_claim(confirm=true)` auto-polls `GET /compensation/result/{guid}`
  (via the new `claim_submission_result` read tool) when `POST /compensation`
  returns its verified bare-GUID-string response, and attaches the result under
  `submission_result`; the `client` block in that result is replaced with
  `"<redacted>"` unless `MYGPI_VERBOSE=1` (it carries names/birthDate/contact
  info beyond `REDACT_KEYS`). Polling is best-effort — if it fails, the
  (already-successful) submission response is still returned.
* **No auto-submit, no payment tools.** There are no tools for `policy-pay`,
  `policy-pay-process`, `wallet/*`, `register-payment` or `purchaseapplication`,
  and no unguarded writes. `logout` is a CLI operation only, never an MCP tool.
* **PII redacted by default** (`REDACT_KEYS`: `personalNumber`, `mobile`, `email`,
  `bankAccountNumber`, `iban`, `phone`, `phoneNumber`, `policyNumber`,
  `policyDownloadKey`, `wordingDownloadKey`, …), including nested dicts/lists and
  the dry-run previews. Set `MYGPI_VERBOSE=1` to disable redaction.
* `raw_get` rejects `..` segments, full URLs (`://`) and embedded `?` — GET only.
* Tokens never appear in tool output or error messages. Auth failures return
  `{"error", "code", "remediation"}` with typed codes: `no_session`,
  `refresh_missing`, `refresh_rejected`, `keychain_error`, `network_error`.

## Auth & Hardening

The MCP server is **token-only** — it never stores, accepts or prompts passwords.
`accounts.gpih.ge` only permits `https://mygpi.ge/{lang}/identity` as a PKCE
redirect, so setup is passwordless:

```bash
~/.hermes/venvs/mygpi-mcp/bin/mygpi-auth pkce-url        # open URL in a browser
~/.hermes/venvs/mygpi-mcp/bin/mygpi-auth pkce-finish --url '<landing URL>'
# or: mygpi-auth import-token ...    # adopt a browser/portal session
# or: mygpi-auth login               # password grant (password never stored)
~/.hermes/venvs/mygpi-mcp/bin/mygpi-auth status
```

* **macOS Keychain storage:** on darwin with the default session path, the refresh
  token is stored in the Keychain (service `mygpi-refresh`, account `mygpi`,
  via `/usr/bin/security -i` over stdin — never on argv) and stripped from
  `~/.mygpi/session.json` (mode `0600`, `refresh_token_storage: keychain`).
  `mygpi-auth migrate-keychain` moves an existing file-stored token.
* **Fallback:** `MYGPI_KEYCHAIN=0`, or `MYGPI_SESSION` pointing elsewhere, means
  file-only storage (`0600`) and the login Keychain is never touched.
* **Refresh:** guarded by a module-level lock (re-checked inside the lock, so
  concurrent requests don't race rotation); a `401` forces one
  `get_access_token(force_refresh=True)` and retries once.
* **Logout:** `mygpi-auth logout` revokes at `POST /connect/revocation`
  (`--local-only` skips the network call), deletes the Keychain entry and
  unlinks `session.json` + `pkce.json`.

Env: `MYGPI_SESSION` (alternate session file), `MYGPI_KEYCHAIN=0` (file-only),
`MYGPI_VERBOSE=1` (no redaction).

## Run / Hermes config

```bash
~/.hermes/venvs/mygpi-mcp/bin/mygpi-mcp                       # packaged entry point
~/.hermes/venvs/mygpi-mcp/bin/python server.py                # shim, still works
```

Hermes (`mcp_servers.mygpi`, set via `hermes -p default config set …`):

```yaml
command: /Users/tony/.hermes/venvs/mygpi-mcp/bin/mygpi-mcp
args: []
env:
  MYGPI_SESSION: /Users/tony/.mygpi/session.json
```

Tests (offline, zero network): `~/.hermes/venvs/mygpi-mcp/bin/python -m unittest
discover -s tests -v`. Smoke (read-only + dry-runs, clean-shell safe):
`python scripts/mcp_smoke.py`.

## Tool Verification Matrix

`verified` = exercised live in this build's smoke/unit runs (reads only).
`verified (shape)` = request/response shape matches a real accepted portal
call captured out-of-band (HAR, gate t_72a6bc88) for one specific variant;
this code itself has made zero live calls for that tool (card t_e2df6f4b
made no live writes either — offline tests only). `unverified` = not
exercised live and not shape-matched against a live capture — endpoint known
from portal recovery, including write tools that are only dry-run/unit-tested.
`unknown` = not yet assessed. No real policy numbers, person IDs, IBANs,
phones, emails or tokens appear in this table — examples use
`<policy-number>` placeholders.

| Tool | Endpoint | Status | Notes |
|---|---|---|---|
| session_status | local session file | verified | token state only, no network |
| whoami | GET /person/profile-info | verified | redacted profile |
| list_policies | GET /policy/policy-by-person | verified | |
| policy_details | GET /policy/policy-details | unverified | `policyNumber`, `product` |
| policy_payments | GET /payment/policy-payments | unverified | |
| payment_history | GET /payment/policy-payments-history | unverified | |
| saved_cards | GET /payment/user-saved-cards | unverified | |
| list_claims | GET /compensation/claims-by-personid | unverified | |
| claim_details | GET /compensation/claim-detail | unverified | `claimNumber`, `type` |
| claim_statuses | GET /dictionary/claim-status | unverified | |
| booking_limits | GET /DoctorBooking/booking-limits | unverified | |
| insured_list | GET /DoctorBooking/insured-list | unverified | |
| patient_info | GET /DoctorBooking/patient-info | unverified | `insuredKey` |
| clinics | GET /DoctorBooking/clinics | unverified | `policyKey` |
| doctors | GET /DoctorBooking/doctors | unverified | |
| find_slots | POST /DoctorBooking/find-time-slots | unverified | read-only despite POST |
| my_bookings | GET /DoctorBooking/my-bookings | unverified | |
| booking_details | GET /DoctorBooking/booking-details | unverified | |
| search_services | GET /dictionary/medical-group-services | unverified | |
| cities | GET /dictionary/cities | unverified | |
| person_contact | GET /person/getwithcontactinfo | unverified | |
| raw_get | GET <relative path> | unverified | path-validated escape hatch |
| expense_policies | GET /policyexpense/policies | verified | smoke |
| policy_expenses | GET /policyexpense/policy-expenses | unverified | `policyID` param |
| policy_expense_details | GET /policyexpense/policy-expenses-detail | unverified | `policyId` param |
| health_referrals | GET /dashboard/health-referrals | verified | smoke |
| list_appeals | GET /appeal/medical-appointments | verified | smoke |
| appeal_details | GET /appeal/medical-appointment-details | unverified | `appointmentServiceId` |
| appeal_policies | GET /appeal/policies | unverified | |
| list_communications | GET /Communication/get-communications | verified | smoke |
| has_unread_messages | GET /messaging/has-unread-messages | verified | smoke |
| policy_cards | GET /dashboard/policy-cards | verified | smoke |
| download_policy_document | GET /document/{file\|policy}?urlKey= | unverified | `0600` save or base64 ≤5 MB |
| download_claim_attachment | GET /attachment/download-attachment?id= | unverified | same safe binary handling |
| dashboard_block | GET /dashboard/{block} | verified | allowlist; smoke covers `health-block` |
| reserve_slot | POST /DoctorBooking/reserve-slot | unverified | dry-run guard unit-tested; live write NOT yet exercised |
| confirm_booking | POST /DoctorBooking/confirm-bookings | unverified | dry-run guard unit-tested; live write NOT yet exercised |
| cancel_booking | POST /DoctorBooking/cancel-booking | unverified | dry-run guard unit-tested; live write NOT yet exercised |
| upload_attachment | POST /attachment/add | verified (shape) | multipart field `file` + response shape (`[{id, fileName, fileExtenction, length}]`) match a live portal capture (gate t_72a6bc88); this code was not executed live |
| claim_submission_result | GET /compensation/result/{guid} | verified (shape) | response shape (`claimId, claimNumber, success, product, client, feedbackSent`) matches a live portal capture (gate t_72a6bc88); `client` is redacted; this code was not executed live |
| submit_claim | POST /compensation | verified (shape) | request body (no top-level `id`, top-level `client`, canned `wizardState`, no `externalInsurerID` unless `is_external_insurer=true`, no `addNewCard`) and bare-GUID-string response match a live portal capture for product=1 (medical) / compensationType=2; guarantee-letter (3) and stomatology (2) variants, and whether `client`/`wizardState`/the dropped fields are actually *required* by the server, remain unverified; this code was not executed live |

## Claim `saveModel` variants (`submit_claim`, `product`)

Recovered from the live portal SPA chunks; `uploaded_files` is required and a
one-level-nested `[[attachment]]` value is flattened. Invalid `product` or empty
`uploaded_files` returns `{"error": …}` with zero HTTP calls.

* `1` Medical: full model incl. `quickCompensationList`, bank fields,
  `recipient`, `compensationType`, `clientTransactionID`. **Verified (shape)**
  against a live capture with `compensationType=2`.
* `2` Stomatology: same as Medical, **without** `quickCompensationList`.
  Unverified.
* `3` Guarantee Letter: minimal keys only (`policyID`, `claimNo`, `policyNumber`,
  `people`, `holder`, `policyHolderID`, `isContactMenegerToClient`,
  `isExternalInsurer`, `uploadedFiles`, `fileUploadComment`, `mobile`).
  Unverified.
* `externalInsurerID` is only included (in every product's `saveModel`) when
  `is_external_insurer=true`; `addNewCard` and a top-level `id` are never sent
  — the live capture (product=1, compensationType=2) sent neither, and
  `is_external_insurer=false` in that capture, so the conditional-inclusion
  branch itself is unverified.
* `wizardState` is always the portal's canned step-state structure
  (`claims.build_wizard_state()`: all 8 wizard steps marked visited, parked at
  `summary/summary`), not `{}` — this matches the structure of a live capture,
  though whether the server actually validates it is unverified.
* `client` (from `GET /person/getpersonwithcontactinfo`) is only sent at the
  top level when the caller passes it; the live capture always sent one.
* **Response**: `POST /compensation` returns a bare JSON **string** (a 36-char
  GUID), not an object — verified against the live capture. `submit_claim`
  checks for a 36-char, 4-dash string and, if found with `status=200`,
  automatically polls `GET /compensation/result/{guid}` (`claim_submission_result`)
  and attaches it as `submission_result` (with `client` redacted). Polling
  failures are swallowed — the original submission response is still returned.

## Attachment upload (`upload_attachment`)

`POST /attachment/add` (multipart, single `file` field) returns a JSON
**array** of `{id, fileName, fileExtenction (sic), length}` records — verified
against a live capture. Pass `data[0]` from the upload response straight into
`submit_claim(uploaded_files=[...])`; `normalize_uploaded_files` flattens one
level of list nesting so both `[rec]` and `[[rec]]` work.

## Editing a claim (`add_claim_documents`)

Adds documents to an **existing** claim, the way the portal's "edit claim" button does it:
the wizard re-opens with the claim's own `claimNo` and an empty file list, uploads the new
files (`POST /attachment/add`) and re-submits through `POST /compensation` carrying **only the
new files**. The body is rebuilt from `GET /compensation/claim-detail` with the portal's own
mapping, quirks included (holder re-created with a random guid and id 0, first/last name from
splitting `policyHolder`, gender hard-coded to 2); `tests/fixtures/claim_edit_stomatology.json`
is an anonymised copy of a live capture and the test asserts byte-for-byte structural equality.

```
claim_details(claim_number, type_id)                       -> status, attachments
add_claim_documents(claim_number, type_id, [paths])        # dry-run: reads only, shows scrubbed body
add_claim_documents(..., backup_dir="/safe/dir", confirm=true)
```

- **Dry-run exception:** unlike the other writes it performs two read-only GETs (claim detail,
  person record), because the preview body is built from them. It never uploads or posts.
- Editable only in claim status 1 (sent) or 3 (needs editing). `type_id` must equal the claim's
  `applicationType`: **4 stomatology** (shape verified live), **1 medical** (derived from the SPA
  code, never captured; `confirm` needs `allow_unverified=true`). Guarantee letters: unsupported.
- `confirm=true` order: optional backup of existing attachments -> upload every file (any failure
  aborts **before** the edit) -> `POST /compensation` -> poll result -> re-read the claim and report
  `verification` (attachments before/after). If the server turned out to *replace* the list instead
  of appending, the result carries a `warning`.
- Prefer JPEG/PDF. The portal's browser uploader recompresses PNGs heavily (1.3 MB -> 86 KB seen);
  this tool uploads the bytes unchanged.
- `scripts/net_recorder.js` is how the shape was captured: inject it with
  `Page.addScriptToEvaluateOnNewDocument`; it logs portal API calls to `localStorage.__net` (never
  tokens/cookies) and, with `localStorage.__net_cfg = {"block": ["POST /api/compensation"]}`
  (anchored regexes over `METHOD /path`), records a write and does not send it.

## Booking / claim recipes

```
insured_list() -> clinics(policy_key) -> doctors(...) -> find_slots(...)
reserve_slot(...)            (confirm=true)  -> bookingKey
confirm_booking([bookingKey]) (confirm=true) -> appointment

list_policies() -> person_contact(person_id) -> search_services("analysis")
upload_attachment("/path/receipt.pdf")                          (confirm=true)
submit_claim(policy_number="<policy-number>", uploaded_files=[...])  (confirm=true)
```
