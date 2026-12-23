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
