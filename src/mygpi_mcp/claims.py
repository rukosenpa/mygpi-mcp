"""Claim construction + attachment helpers (static, no network here)."""

from __future__ import annotations

import mimetypes
from pathlib import Path

VALID_PRODUCTS = (1, 2, 3)  # 1 medical, 2 stomatology, 3 guarantee letter

# Wizard steps as walked by the portal SPA, in order, for the canned
# wizardState sent at submit time (observed live for product=1/compensationType=2;
# https://mgapi.mygpi.ge/api POST /compensation, gate t_72a6bc88).
WIZARD_STEPS = (
    ("policies", "policies"),
    ("policies", "holderInfo"),
    ("policies", "compensation-type"),
    ("quick-compensation", "quick-compensation"),
    ("quick-compensation", "file-upload"),
    ("recipient", "recipient"),
    ("recipient", "recipient-bank-accaount"),  # sic, matches the portal's typo
    ("summary", "summary"),
)


def build_wizard_state() -> dict:
    """Canned wizardState the portal sends on submit: every step visited, none
    skipped, parked at summary/summary. Structure observed live; exact string
    values (e.g. stepTitle) were not captured byte-for-byte."""
    keys = [f"{step}/{sub}" for step, sub in WIZARD_STEPS]
    step_order: dict = {}
    for i, key in enumerate(keys):
        entry: dict = {}
        if i > 0:
            entry["prev"] = keys[i - 1]
        if i < len(keys) - 1:
            entry["next"] = keys[i + 1]
        step_order[key] = entry
    step_names = {f"{step}/{sub}": {"stepName": step, "subStepName": sub}
                 for step, sub in WIZARD_STEPS}
    step_paths = {f"{step}/{sub}": [step, sub] for step, sub in WIZARD_STEPS}
    step_history = [{"stepName": step, "stepValue": {"subStepName": sub, "state": "set"}}
                    for step, sub in WIZARD_STEPS]
    return {
        "stepHistory": step_history,
        "root": "compensation",
        "stepOrder": step_order,
        "stepNames": step_names,
        "stepPaths": step_paths,
        "stepTitle": "Compensation",
        "currentStep": "summary/summary",
        "currentStepName": "summary",
        "currentSubStepName": "summary",
        "isFirstStep": False,
        "isLastStep": True,
        "visitedSteps": {key: True for key in keys},
        "skippedSteps": {key: False for key in keys},
    }


def normalize_uploaded_files(uploaded_files) -> list | None:
    """Flatten one level of nesting; return None when the value is unusable."""
    if not isinstance(uploaded_files, list) or not uploaded_files:
        return None
    flat: list = []
    for item in uploaded_files:
        if isinstance(item, list):
            flat.extend(item)
        else:
            flat.append(item)
    if not flat or any(not isinstance(i, dict) or not i for i in flat):
        return None
    return flat


def build_claim_application(policy_id: int, policy_number: str,
                            quick_compensation_list: list,
                            uploaded_files: list, compensation_type: int = 2,
                            product: int = 1, policy_holder_id=None,
                            holder_guid=None, recipient_guid=None,
                            recipient_id=None, bank_account_number=None,
                            bank_account_data_type_id=None, bank_account_id: int = 0,
                            people=None, mobile=None, file_upload_comment: str = "",
                            claim_no: str = "", external_insurer_id=None,
                            is_external_insurer: bool = False,
                            client: dict | None = None) -> dict | None:
    """Build the POST /compensation application dict, or None if invalid."""
    if product not in VALID_PRODUCTS:
        return None
    files = normalize_uploaded_files(uploaded_files)
    if files is None:
        return None
    if product == 3:
        save_model = {
            "policyID": policy_id, "claimNo": claim_no,
            "policyNumber": policy_number, "people": people or [],
            "holder": holder_guid, "policyHolderID": policy_holder_id,
            "isContactMenegerToClient": False,
            "isExternalInsurer": is_external_insurer,
            "uploadedFiles": files, "fileUploadComment": file_upload_comment,
            "mobile": mobile,
        }
    else:
        save_model = {
            "claimNo": claim_no, "policyID": policy_id,
            "policyNumber": policy_number, "people": people or [],
            "recipient": recipient_guid, "holder": holder_guid,
            "policyHolderID": policy_holder_id, "recipientID": recipient_id,
            "bankAccountNumber": bank_account_number,
            "bankAccountDataTypeId": bank_account_data_type_id,
            "bankAccountId": bank_account_id,
            "compensationType": compensation_type, "totalAmount": 0,
            "isContactMenegerToClient": False,
            "isExternalInsurer": is_external_insurer,
            "uploadedFiles": files, "fileUploadComment": file_upload_comment,
            "mobile": mobile, "clientTransactionID": None,
        }
        if product == 1:
            save_model["quickCompensationList"] = quick_compensation_list or []
    if is_external_insurer:
        # Portal only sends externalInsurerID when isExternalInsurer is true;
        # UNVERIFIED (the captured claim had isExternalInsurer=False).
        save_model["externalInsurerID"] = external_insurer_id
    # No top-level "id" and no "addNewCard" - the live capture (product=1,
    # compensationType=2) sends neither; wizardState is the portal's canned
    # step-state structure, not {}.
    application = {
        "currency": 1, "product": product,
        "wizardState": build_wizard_state(), "saveModel": save_model, "IsWeb": True,
    }
    if client is not None:
        application["client"] = client
    return application


def attachment_info(file_path: str) -> tuple[Path | None, dict]:
    """Resolve + stat an attachment path. Returns (path, info) or (None, error)."""
    p = Path(file_path).expanduser()
    if not p.is_file():
        return None, {"error": f"no such file: {p}"}
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return p, {"filename": p.name, "size_bytes": p.stat().st_size,
               "content_type": mime}


def build_multipart(p: Path, payload: bytes, boundary: str, content_type: str) -> bytes:
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{p.name}\"\r\nContent-Type: {content_type}\r\n\r\n").encode()
    return head + payload + f"\r\n--{boundary}--\r\n".encode()


# ---------------------------------------------------------------------------
# Editing an existing claim (adding documents)
#
# The portal's "edit claim" button reopens the claim wizard with the claim's own
# `claimNo` and an EMPTY list of uploaded files; the final `POST /compensation`
# then carries only the newly uploaded files (observed live, stomatology claim,
# summary step; see tests/fixtures/claim_edit_stomatology.json). Everything else
# is re-derived from GET /compensation/claim-detail by the portal's own mapper
# (`MedicalClaim/Stomatology ... .map(claimDetail)` in the SPA bundle), including
# its quirks, which are reproduced here on purpose:
#   - the holder is re-created as a client-side random guid, id 0;
#   - first/last name come from splitting `policyHolder` on a space
#     (shift() / pop()), so a "Surname Name" holder is stored swapped;
#   - gender is hard-coded to 2 (the SPA's `Gender.Female`);
#   - top-level `client` = GET /person/getpersonwithcontactinfo with `guid` swapped for
#     yet another random guid (all other fields identical, checked against a live capture).

from .wizard_states import STOMATOLOGY_EDIT as _STOMATOLOGY_EDIT_WIZARD_STATE
import copy
import uuid

# claim-detail `applicationType` -> `product` of POST /compensation.
# Verified live: 4 (stomatology) -> 2.  1 (medical) is derived from the SPA
# code only and has never been captured.
EDIT_PRODUCT_BY_TYPE = {4: 2, 1: 1}
EDIT_VERIFIED_TYPES = (4,)
# claimStatusId values whose rows show the portal's edit icon:
# 1 sent, 3 needs editing.  (2 received, 4 refused, 7 approved, 8 in review: no.)
EDITABLE_STATUS_IDS = (1, 3)
# `bankAccountDataTypeId` the wizard sent when the account was picked from the
# saved list (captured). Not derivable from claim-detail.
DEFAULT_BANK_ACCOUNT_DATA_TYPE_ID = 3
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024  # the wizard states "20MB"


def _quick_compensation_from_detail(detail: dict) -> list | None:
    items = detail.get("quickCompensationList")
    if items is None:
        return None
    return [{
        "name": [" " + s.get("serviceName", "") for s in (q.get("medicalServices") or [])],
        "appointmentServiceId": q.get("appointmentServiceId"),
        "medicalServiceGroupId": q.get("medicalServiceGroupId"),
        "medicalServiceTypeId": q.get("medicalServiceTypeId"),
        "medicalServices": q.get("medicalServices"),
        "medicalServiceSubGroupId": q.get("medicalServiceSubGroupId"),
        "medicalServiceTypeName": q.get("medicalServiceTypeName"),
    } for q in items]


def check_claim_editable(detail: dict, type_id: int) -> str | None:
    """Return an error message when `detail` must not be edited, else None."""
    if not isinstance(detail, dict) or not detail.get("claimNo"):
        return "claim-detail returned no claim"
    if detail.get("applicationType") != type_id:
        return (f"type_id {type_id} does not match the claim's applicationType "
                f"{detail.get('applicationType')}")
    if type_id not in EDIT_PRODUCT_BY_TYPE:
        return (f"editing claims of type {type_id} is not supported "
                f"(supported: {sorted(EDIT_PRODUCT_BY_TYPE)})")
    status = detail.get("claimStatusId")
    if status not in EDITABLE_STATUS_IDS:
        return (f"claim status {status} ({detail.get('claimStatus')}) is not editable; "
                f"the portal offers edit only for status ids {list(EDITABLE_STATUS_IDS)}")
    return None


def build_claim_edit_application(detail: dict, uploaded_files: list, client: dict,
                                 comment: str | None = None,
                                 bank_account_data_type_id: int = DEFAULT_BANK_ACCOUNT_DATA_TYPE_ID,
                                 guid: str | None = None,
                                 client_guid: str | None = None) -> dict | None:
    """Build the POST /compensation body that adds `uploaded_files` to the claim
    described by `detail` (raw GET /compensation/claim-detail data).
    Returns None for unusable input; callers run `check_claim_editable` first."""
    files = normalize_uploaded_files(uploaded_files)
    product = EDIT_PRODUCT_BY_TYPE.get(detail.get("applicationType"))
    if files is None or product is None or not isinstance(client, dict):
        return None
    guid = guid or str(uuid.uuid4())
    # The portal's top-level `client` is the person record with its guid replaced by a
    # third client-side random guid (differs from the holder guid and the record's own).
    client = {**client, "guid": client_guid or str(uuid.uuid4())}
    holder = (detail.get("policyHolder") or "").split(" ")
    mobile = detail.get("mobile")
    quick = _quick_compensation_from_detail(detail) if product == 1 else None
    person = {
        "id": 0, "guid": guid, "citizenship": 0,
        "personalNumber": detail.get("policyHolderPersonalNo"),
        "birthDate": detail.get("paymentReceiverBirthDate"),
        "firstName": holder[0], "lastName": holder[-1],
        "firstNameEn": "", "lastNameEn": "", "gender": 2,
        "contactInfo": {"mobile": mobile, "email": "", "city": 0, "address": ""},
        "additional": {"isPoliticallyActive": False, "position": "", "jobType": "",
                       "relationStatus": ""},
    }
    save_model = {
        "claimNo": detail["claimNo"], "policyID": detail.get("policyId"),
        "policyNumber": detail.get("policyNo"), "people": [person],
        "recipient": guid, "holder": guid,
        "policyHolderID": detail.get("policyHolderId"),
        "recipientID": detail.get("policyHolderId"),
        "bankAccountNumber": detail.get("bankAccountString"),
        "bankAccountDataTypeId": bank_account_data_type_id,
        "bankAccountId": detail.get("bankAccountId") or 0,
        "compensationType": 1 if quick else 2, "totalAmount": 0,
        "isContactMenegerToClient": False,
        "isExternalInsurer": bool(detail.get("hasOtherInsuranceCompanyPolicy")),
        "uploadedFiles": files, "fileUploadComment": comment or None,
        "mobile": mobile, "clientTransactionID": None,
    }
    if product == 1:
        save_model["quickCompensationList"] = quick if quick is not None else []
    if "OtherInsuranceCompanyId" in detail:
        save_model["externalInsurerID"] = detail["OtherInsuranceCompanyId"]
    wizard = (copy.deepcopy(_STOMATOLOGY_EDIT_WIZARD_STATE) if product == 2
              else build_wizard_state())
    return {"currency": 1, "product": product, "saveModel": save_model,
            "wizardState": wizard, "client": client, "IsWeb": True}
