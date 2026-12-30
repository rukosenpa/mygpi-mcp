"""MyGPI MCP server (GPI Holding, Georgia).

Exposes the portal's private API (https://mgapi.mygpi.ge/api) as MCP tools.
Read tools are safe. Write tools are dry-run unless confirm=True.
Token-only: never stores, accepts or prompts passwords.
"""

from __future__ import annotations

import functools
import time
import uuid
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import auth, claims
from . import client
from .client import REDACT_KEYS  # noqa: F401  (re-exported for callers/tests)

API = client.API
AUTH = auth.AUTH
CLIENT_ID = auth.CLIENT_ID
SCOPE = auth.SCOPE
UA = auth.UA
CTX = client.CTX
PRODUCT = {"medical": 1, "stomatology": 2, "guarantee_letter": 3}
# Portal sends this header on writes (observed on POST /attachment/add and
# POST /compensation; gate t_72a6bc88).
WRITE_HEADERS = {"x-source-id": "1"}

DASHBOARD_BLOCKS = {
    "policy-cards", "health-block", "health-personal-doctor",
    "health-referrals", "health-bookings", "auto-block", "person-loyalty",
    "bruno-summary", "bruno-benefits", "bruno-points", "renewal-policies",
    "voovly-benefits",
}

mcp = MCPServer("mygpi")


def _auth_safe(fn):
    """Convert AuthError / transport failures into structured error dicts."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except auth.AuthError as e:
            return {"error": e.message, "code": e.code, "remediation": e.remediation}
        except Exception as e:  # transport / unexpected, no token material
            return {"error": f"request failed: {type(e).__name__}",
                    "code": "network_error",
                    "remediation": "Check network and session, then retry."}
    return wrapper


def _load() -> dict:
    return auth.load_session()


def _save(s: dict) -> None:
    auth.save_session(s)


def _token() -> str:
    return auth.get_access_token()


def _call(method, path, params=None, body=None, raw_body=None,
          content_type="application/json", headers=None):
    return client._call(method, path, params, body, raw_body, content_type, headers=headers)


def _out(status, payload, redact=True):
    return client._out(status, payload, redact)


def _scrub(o):
    return client._scrub(o)


def _get(path, **params):
    return client._get(path, **params)


def _post(path, body, headers=None, **params):
    return client._post(path, body, headers=headers, **params)


def _guard(confirm, action, request):
    return client._guard(confirm, action, request)


# ------------------------------------------------------------------ read tools

@mcp.tool()
@_auth_safe
def session_status() -> dict:
    """Token state: who the session belongs to and how long it stays valid."""
    s = _load()
    left = int(float(s.get("obtained_at", 0)) + float(s.get("expires_in", 0)) - time.time())
    return {"session_file": str(auth.session_path()),
            "expires_in_seconds": max(left, 0),
            "has_refresh_token": bool(s.get("refresh_token")),
            "scope": s.get("scope")}


@mcp.tool()
@_auth_safe
def whoami() -> dict:
    """Profile of the authenticated person (GET /person/profile-info)."""
    return _get("/person/profile-info")


@mcp.tool()
@_auth_safe
def list_policies() -> dict:
    """All insurance policies of the person (GET /policy/policy-by-person)."""
    return _get("/policy/policy-by-person")


@mcp.tool()
@_auth_safe
def policy_details(policy_number: str, product: int) -> dict:
    """Policy details + payment schedule (GET /policy/policy-details)."""
    return _get("/policy/policy-details", policyNumber=policy_number, product=product)


@mcp.tool()
@_auth_safe
def policy_payments() -> dict:
    """Outstanding balance per policy (GET /payment/policy-payments)."""
    return _get("/payment/policy-payments")


@mcp.tool()
@_auth_safe
def payment_history() -> dict:
    """Payment history (GET /payment/policy-payments-history)."""
    return _get("/payment/policy-payments-history")


@mcp.tool()
@_auth_safe
def saved_cards() -> dict:
    """Saved bank cards (GET /payment/user-saved-cards)."""
    return _get("/payment/user-saved-cards")


@mcp.tool()
@_auth_safe
def list_claims() -> dict:
    """Reimbursement applications (GET /compensation/claims-by-personid)."""
    return _get("/compensation/claims-by-personid")


@mcp.tool()
@_auth_safe
def claim_details(claim_number: str, type_id: int) -> dict:
    """One claim (GET /compensation/claim-detail). type_id: 1 medical, 2 stomatology, 3 guarantee letter."""
    return _get("/compensation/claim-detail", claimNumber=claim_number, type=type_id)


@mcp.tool()
@_auth_safe
def claim_statuses() -> dict:
    """Claim status dictionary (GET /dictionary/claim-status)."""
    return _get("/dictionary/claim-status")


@mcp.tool()
@_auth_safe
def booking_limits() -> dict:
    """How many appointments the policy allows (GET /DoctorBooking/booking-limits)."""
    return _get("/DoctorBooking/booking-limits")


@mcp.tool()
@_auth_safe
def insured_list() -> dict:
    """Insured people + policyKey (GET /DoctorBooking/insured-list)."""
    return _get("/DoctorBooking/insured-list")


@mcp.tool()
@_auth_safe
def patient_info(insured_key: str) -> dict:
    """Patient card incl. personal doctor (GET /DoctorBooking/patient-info)."""
    return _get("/DoctorBooking/patient-info", insuredKey=insured_key)


@mcp.tool()
@_auth_safe
def clinics(policy_key: str, consultation_type_id: int = 1) -> dict:
    """Clinics available for the policy (GET /DoctorBooking/clinics)."""
    return _get("/DoctorBooking/clinics", policyKey=policy_key,
                consultationTypeID=consultation_type_id)


@mcp.tool()
@_auth_safe
def doctors(insured_key: str, policy_key: str, clinic_id: str, branch_id: str,
            consultation_type_id: int = 1, visit_type_id: int = 1) -> dict:
    """Doctors for clinic/branch (GET /DoctorBooking/doctors)."""
    return _get("/DoctorBooking/doctors", insuredKey=insured_key, policyKey=policy_key,
                consultationTypeID=consultation_type_id, clinicID=clinic_id,
                branchID=branch_id, visitTypeID=visit_type_id)


@mcp.tool()
@_auth_safe
def find_slots(insured_key: str, doctor_ids: list[str], clinic_id: str, branch_id: str,
               visit_type_id: int = 1) -> dict:
    """Free time slots (POST /DoctorBooking/find-time-slots). Read-only despite POST."""
    return _post("/DoctorBooking/find-time-slots", {
        "insuredKey": insured_key, "doctorIDs": doctor_ids,
        "visitTypeID": visit_type_id, "clinicID": clinic_id, "branchID": branch_id,
    })


@mcp.tool()
@_auth_safe
def my_bookings(page: int = 0, page_size: int = 10) -> dict:
    """Existing appointments (GET /DoctorBooking/my-bookings)."""
    return _get("/DoctorBooking/my-bookings", page=page, pageSize=page_size)


@mcp.tool()
@_auth_safe
def booking_details(booking_key: str) -> dict:
    """One appointment (GET /DoctorBooking/booking-details)."""
    return _get("/DoctorBooking/booking-details", bookingKey=booking_key)


@mcp.tool()
@_auth_safe
def search_services(name_fragment: str = "", flag: int = 0) -> dict:
    """Medical service catalogue (GET /dictionary/medical-group-services)."""
    return _get("/dictionary/medical-group-services", flag=flag, nameFragment=name_fragment)


@mcp.tool()
@_auth_safe
def cities() -> dict:
    """City dictionary (GET /dictionary/cities)."""
    return _get("/dictionary/cities")


@mcp.tool()
@_auth_safe
def person_contact(person_id: int) -> dict:
    """Contact block of a person (GET /person/getwithcontactinfo)."""
    return _get("/person/getwithcontactinfo", personId=person_id)


@mcp.tool()
@_auth_safe
def raw_get(path: str, params: dict | None = None) -> dict:
    """Read-only escape hatch for an endpoint not wrapped yet (GET only)."""
    if "://" in path or "?" in path or ".." in path.split("/"):
        return {"error": f"invalid path: {path!r}"}
    if not path.startswith("/"):
        path = "/" + path
    return _get(path, **(params or {}))


# --- expenses

@mcp.tool()
@_auth_safe
def expense_policies() -> dict:
    """Policies with expenses (GET /policyexpense/policies)."""
    return _get("/policyexpense/policies")


@mcp.tool()
@_auth_safe
def policy_expenses(policy_id: int) -> dict:
    """Expenses for a policy (GET /policyexpense/policy-expenses)."""
    return _get("/policyexpense/policy-expenses", policyID=policy_id)


@mcp.tool()
@_auth_safe
def policy_expense_details(policy_id: int, service_type_id: int,
                           limit_currency_code: str) -> dict:
    """Expense detail (GET /policyexpense/policy-expenses-detail)."""
    return _get("/policyexpense/policy-expenses-detail", policyId=policy_id,
                serviceTypeId=service_type_id, limitCurrencyCode=limit_currency_code)


# --- referrals / appeals

@mcp.tool()
@_auth_safe
def health_referrals() -> dict:
    """Health referrals (GET /dashboard/health-referrals)."""
    return _get("/dashboard/health-referrals")


@mcp.tool()
@_auth_safe
def list_appeals() -> dict:
    """Appeals / medical appointments (GET /appeal/medical-appointments)."""
    return _get("/appeal/medical-appointments")


@mcp.tool()
@_auth_safe
def appeal_details(appointment_service_id: int | str) -> dict:
    """One appeal (GET /appeal/medical-appointment-details)."""
    return _get("/appeal/medical-appointment-details",
                appointmentServiceId=appointment_service_id)


@mcp.tool()
@_auth_safe
def appeal_policies() -> dict:
    """Policies available for appeals (GET /appeal/policies)."""
    return _get("/appeal/policies")


# --- communications

@mcp.tool()
@_auth_safe
def list_communications() -> dict:
    """Communications (GET /Communication/get-communications)."""
    return _get("/Communication/get-communications")


@mcp.tool()
@_auth_safe
def has_unread_messages() -> dict:
    """Unread message flag (GET /messaging/has-unread-messages)."""
    return _get("/messaging/has-unread-messages")


# --- e-cards / documents

@mcp.tool()
@_auth_safe
def policy_cards() -> dict:
    """E-cards (GET /dashboard/policy-cards)."""
    return _get("/dashboard/policy-cards")


@mcp.tool()
@_auth_safe
def download_policy_document(url_key: str, doc_kind: str = "file",
                             save_to: str | None = None) -> dict:
    """Download a policy document (GET /document/{file|policy}?urlKey=...)."""
    if doc_kind not in ("file", "policy"):
        return {"error": f"invalid doc_kind: {doc_kind!r} (expected 'file' or 'policy')"}
    return client.download(f"/document/{doc_kind}", {"urlKey": url_key}, save_to)


@mcp.tool()
@_auth_safe
def download_claim_attachment(attachment_id: int | str,
                              save_to: str | None = None) -> dict:
    """Download a claim attachment (GET /attachment/download-attachment?id=...)."""
    return client.download("/attachment/download-attachment",
                           {"id": attachment_id}, save_to)


@mcp.tool()
@_auth_safe
def dashboard_block(block: str, policy_number: str | None = None) -> dict:
    """One dashboard block (GET /dashboard/{block})."""
    if block not in DASHBOARD_BLOCKS:
        return {"error": f"unknown dashboard block: {block!r}"}
    params = {}
    if policy_number is not None and block in ("health-block", "health-personal-doctor"):
        params["policyNumber"] = policy_number
    return _get(f"/dashboard/{block}", **params)


# ------------------------------------------------------------------ write tools

@mcp.tool()
@_auth_safe
def reserve_slot(insured_key: str, policy_key: str, doctor_id: str,
                 date_begin: str, date_end: str, clinic_id: str,
                 visit_type_id: int = 1, consultation_type_id: int = 1,
                 specialty_id: int | None = None, service_id: int | None = None,
                 replace_booking_key: str | None = None, confirm: bool = False) -> dict:
    """Hold a time slot for 5 minutes (POST /DoctorBooking/reserve-slot). Dry-run by default."""
    body = {
        "insuredKey": insured_key, "policyKey": policy_key, "doctorID": doctor_id,
        "clinicID": clinic_id, "dateBegin": date_begin, "dateEnd": date_end,
        "visitTypeID": visit_type_id, "consultationTypeID": consultation_type_id,
        "specialtyID": specialty_id, "serviceID": service_id,
    }
    if replace_booking_key:
        body["replaceBookingKey"] = replace_booking_key
    preview = _guard(confirm, "hold appointment slot",
                     {"POST": "/DoctorBooking/reserve-slot", "body": body})
    return preview or _post("/DoctorBooking/reserve-slot", body)


@mcp.tool()
@_auth_safe
def confirm_booking(booking_keys: list[str], cancel_booking_key: str | None = None,
                    confirm: bool = False) -> dict:
    """Turn held slots into real appointments (POST /DoctorBooking/confirm-bookings). Dry-run by default."""
    body = {"bookingKeys": booking_keys, "cancelBookingKey": cancel_booking_key}
    preview = _guard(confirm, "confirm appointment",
                     {"POST": "/DoctorBooking/confirm-bookings", "body": body})
    return preview or _post("/DoctorBooking/confirm-bookings", body)


@mcp.tool()
@_auth_safe
def cancel_booking(booking_key: str, confirm: bool = False) -> dict:
    """Cancel an appointment or release a hold (POST /DoctorBooking/cancel-booking). Dry-run by default."""
    body = {"bookingKey": booking_key}
    preview = _guard(confirm, "cancel appointment",
                     {"POST": "/DoctorBooking/cancel-booking", "body": body})
    return preview or _post("/DoctorBooking/cancel-booking", body)


@mcp.tool()
@_auth_safe
def upload_attachment(file_path: str, confirm: bool = False) -> dict:
    """Upload a document for a claim (POST /attachment/add, multipart field `file`).
    Dry-run by default. Verified shape: response is a JSON array of
    `{id, fileName, fileExtenction, length}` records (live portal capture,
    gate t_72a6bc88); pass data[0] into submit_claim's uploaded_files as-is."""
    p, info = claims.attachment_info(file_path)
    if p is None:
        return info
    preview = _guard(confirm, "upload claim attachment",
                     {"POST": "/attachment/add", "field": "file", **info})
    if preview is not None:
        return preview
    boundary = "----mygpi" + uuid.uuid4().hex
    payload = claims.build_multipart(p, p.read_bytes(), boundary, info["content_type"])
    status, body = _call("POST", "/attachment/add", None, None, payload,
                         content_type=f"multipart/form-data; boundary={boundary}",
                         headers=WRITE_HEADERS)
    return _out(status, body)


@mcp.tool()
@_auth_safe
def claim_submission_result(application_id: str) -> dict:
    """Poll the result of a POST /compensation submission
    (GET /compensation/result/{guid} -> claimId/claimNumber/success/...).
    Read-only. The `client` block in the response is stripped (redacted)
    unless MYGPI_VERBOSE=1, since it carries names/birthDate/contact info
    beyond the standard REDACT_KEYS fields."""
    out = _get(f"/compensation/result/{application_id}")
    data = out.get("data")
    if isinstance(data, dict) and "client" in data and not client._verbose():
        data = dict(data)
        data["client"] = "<redacted>"
        out = {**out, "data": data}
    return out


@mcp.tool()
@_auth_safe
def submit_claim(policy_id: int, policy_number: str, quick_compensation_list: list[dict],
                 uploaded_files: list, compensation_type: int = 2,
                 product: int = 1, policy_holder_id: int | None = None,
                 holder_guid: str | None = None, recipient_guid: str | None = None,
                 recipient_id: int | None = None, bank_account_number: str | None = None,
                 bank_account_data_type_id: int | None = None,
                 bank_account_id: int = 0, people: list | None = None,
                 mobile: str | None = None, file_upload_comment: str = "",
                 claim_no: str = "", external_insurer_id=None,
                 is_external_insurer: bool = False, client: dict | None = None,
                 confirm: bool = False) -> dict:
    """File a reimbursement (POST /compensation) - dry-run unless confirm=true."""
    if product not in claims.VALID_PRODUCTS:
        return {"error": "invalid product (expected 1 medical, 2 stomatology or 3 guarantee letter)"}
    if not uploaded_files:
        return {"error": "uploaded_files is empty - the wizard requires documents "
                         "(prescription/form #100, income order sheet, payment receipt)"}
    application = claims.build_claim_application(
        policy_id=policy_id, policy_number=policy_number,
        quick_compensation_list=quick_compensation_list,
        uploaded_files=uploaded_files, compensation_type=compensation_type,
        product=product, policy_holder_id=policy_holder_id,
        holder_guid=holder_guid, recipient_guid=recipient_guid,
        recipient_id=recipient_id, bank_account_number=bank_account_number,
        bank_account_data_type_id=bank_account_data_type_id,
        bank_account_id=bank_account_id, people=people, mobile=mobile,
        file_upload_comment=file_upload_comment, claim_no=claim_no,
        external_insurer_id=external_insurer_id,
        is_external_insurer=is_external_insurer, client=client)
    if application is None:
        return {"error": "uploaded_files must be a non-empty list of attachment records"}
    preview = _guard(confirm, "submit insurance claim",
                     {"POST": "/compensation", "body": application})
    if preview is not None:
        return preview
    result = _post("/compensation", application, headers=WRITE_HEADERS)
    # Verified response shape (gate t_72a6bc88): data is a bare 36-char GUID
    # string, not an object - the claim number comes from polling
    # GET /compensation/result/{guid}.
    guid = result.get("data")
    if (result.get("status") == 200 and isinstance(guid, str)
            and len(guid) == 36 and guid.count("-") == 4):
        try:
            result = {**result, "submission_result": claim_submission_result(guid)}
        except Exception:
            pass  # best-effort poll; the submission itself already succeeded
    return result


def _read_json(status_payload):
    """(status, bytes) -> (status, parsed json or None); no redaction (internal use)."""
    import json
    status, payload = status_payload
    try:
        return status, json.loads(payload)
    except (ValueError, TypeError):
        return status, None


@mcp.tool()
@_auth_safe
def add_claim_documents(claim_number: str, type_id: int, file_paths: list[str],
                        comment: str | None = None, backup_dir: str | None = None,
                        allow_unverified: bool = False, confirm: bool = False) -> dict:
    """Add documents to an EXISTING claim (what the portal's "edit claim" button does).

    The portal re-submits the claim through POST /compensation with the claim's own
    claimNo and only the NEW files; the body is rebuilt from GET /compensation/claim-detail
    exactly like the portal's wizard does (see claims.build_claim_edit_application).

    Dry-run by default: performs read-only GETs (claim detail, person record) and returns
    the scrubbed body that would be sent; uploads nothing, writes nothing. With confirm=true:
    optionally backs up the claim's existing attachments to `backup_dir` (0600), uploads the
    files, posts the edit, polls the result and re-reads the claim to report whether the
    attachment list grew (appended) or shrank (replaced).

    type_id is the claim's applicationType from list_claims/claim_details: 4 = stomatology
    (shape verified live), 1 = medical (derived from portal code, needs allow_unverified=true
    with confirm). Only claims in status 1 (sent) or 3 (needs editing) can be edited.
    Prefer JPEG/PDF: the portal's own uploader recompresses PNGs heavily, this tool does not."""
    import json
    if not file_paths:
        return {"error": "file_paths is empty"}
    infos, paths = [], []
    for fp in file_paths:
        p, info = claims.attachment_info(fp)
        if p is None:
            return info
        if info["size_bytes"] > claims.MAX_ATTACHMENT_BYTES:
            return {"error": f"{p.name} is larger than 20MB (portal limit)"}
        infos.append(info)
        paths.append(p)
    status, out = _read_json(_call("GET", "/compensation/claim-detail", {"claimNumber": claim_number,
                                                                        "type": type_id}))
    detail = out if isinstance(out, dict) else None  # raw body = the claim itself
    if status != 200 or not isinstance(detail, dict):
        return {"error": "could not read the claim", "status": status}
    problem = claims.check_claim_editable(detail, type_id)
    if problem:
        return {"error": problem}
    if confirm and type_id not in claims.EDIT_VERIFIED_TYPES and not allow_unverified:
        return {"error": f"editing type {type_id} claims has never been captured live; "
                         "run the dry-run, then pass allow_unverified=true to proceed"}
    status, out = _read_json(_call("GET", "/person/getpersonwithcontactinfo",
                                   {"personId": detail.get("policyHolderId")}))
    person = out if isinstance(out, dict) else None
    if status != 200 or not isinstance(person, dict):
        return {"error": "could not read the person record", "status": status}
    existing = detail.get("attachmentFiles") or []

    def placeholder(info):
        ext = Path(info["filename"]).suffix
        return {"id": "<assigned on upload>", "fileName": info["filename"],
                "fileExtenction": ext, "length": info["size_bytes"]}

    preview_body = claims.build_claim_edit_application(
        detail, [placeholder(i) for i in infos], person, comment)
    if preview_body is None:
        return {"error": "could not build the claim edit request"}
    if not client._verbose():
        preview_body["client"] = "<redacted person record>"
    preview = _guard(confirm, "add documents to existing claim",
                     {"POST": "/compensation", "claim": claim_number,
                      "existing_attachments": [a.get("fileName") for a in existing],
                      "new_files": [i["filename"] for i in infos],
                      "note": "the edit sends only the new files; the server is expected to "
                              "append them to the existing attachments",
                      "body": preview_body})
    if preview is not None:
        return preview

    backed_up = []
    if backup_dir:
        for a in existing:
            ident = a.get("attachmentGuidID") or a.get("attachmentId")
            dest = Path(backup_dir).expanduser() / str(a.get("fileName") or ident)
            res = client.download("/attachment/download-attachment", {"id": ident}, str(dest))
            if res.get("status") != 200:
                return {"error": f"backup of {a.get('fileName')} failed; nothing was changed",
                        "backed_up": backed_up}
            backed_up.append(dest.name)

    uploaded = []
    for p, info in zip(paths, infos):
        boundary = "----mygpi" + uuid.uuid4().hex
        payload = claims.build_multipart(p, p.read_bytes(), boundary, info["content_type"])
        st, body = _read_json(_call("POST", "/attachment/add", None, None, payload,
                                    content_type=f"multipart/form-data; boundary={boundary}",
                                    headers=WRITE_HEADERS))
        data = body  # raw body = [ {id, fileName, ...} ]
        rec = data[0] if isinstance(data, list) and data else None
        if st != 200 or not isinstance(rec, dict) or "id" not in rec:
            return {"error": f"upload of {p.name} failed; the claim was NOT changed",
                    "status": st, "uploaded_so_far": [u.get("fileName") for u in uploaded]}
        uploaded.append(rec)

    application = claims.build_claim_edit_application(detail, uploaded, person, comment)
    result = _post("/compensation", application, headers=WRITE_HEADERS)
    guid = result.get("data")
    if (result.get("status") == 200 and isinstance(guid, str)
            and len(guid) == 36 and guid.count("-") == 4):
        try:
            result = {**result, "submission_result": claim_submission_result(guid)}
        except Exception:
            pass
    result["uploaded"] = [{"id": u.get("id"), "fileName": u.get("fileName")} for u in uploaded]
    if backed_up:
        result["backed_up"] = backed_up
    # Verify rather than assume: did the server append or replace?
    st, after_out = _read_json(_call("GET", "/compensation/claim-detail",
                                     {"claimNumber": claim_number, "type": type_id}))
    after = after_out.get("attachmentFiles") if isinstance(after_out, dict) else None
    if isinstance(after, list):
        names_after = [a.get("fileName") for a in after]
        result["verification"] = {
            "attachments_before": len(existing), "attachments_after": len(after),
            "new_files_present": all(u.get("fileName") in names_after for u in uploaded),
            "existing_kept": all(a.get("fileName") in names_after for a in existing),
        }
        if not result["verification"]["existing_kept"]:
            result["warning"] = ("the server REPLACED the attachment list instead of appending; "
                                 "re-add the previous files" + (" from backup_dir" if backed_up else ""))
    return result


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
