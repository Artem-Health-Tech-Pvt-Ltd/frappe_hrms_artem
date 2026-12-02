import datetime as dt
import json
import uuid

import frappe
from frappe import _
from frappe.utils import now_datetime

try:
    from frappe.utils.background_jobs import enqueue_at
except ImportError:
    try:
        from frappe.utils.scheduler import enqueue_at
    except ImportError:
        enqueue_at = None

from . import api
from .constants import FAILED, MAX_429_RETRIES, PENDING, RETRY_DELAY_SECONDS, SYNCED


def is_uuid(val):
    """Return True if val is a valid UUID string (36-char hex format)."""
    if not val:
        return False
    val_str = str(val).strip()
    try:
        uuid_obj = uuid.UUID(val_str)
        return str(uuid_obj) == val_str.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def ensure_attendance_device_id(doc, method=None):
    """Generate a device UUID for Contract employees when one is missing, and freeze UUID values."""
    if frappe.flags.in_migrate or frappe.flags.in_install or frappe.flags.in_patch:
        return

    doc.flags.attendance_device_id_generated = False
    if doc.employment_type == "Contract" and not doc.attendance_device_id:
        doc.attendance_device_id = str(uuid.uuid4())
        doc.flags.attendance_device_id_generated = True

    # Freeze protection: Once a UUID is set, it cannot be modified afterward.
    # Existing 10- or 12-digit numeric values are NOT frozen.
    if not doc.is_new() and not getattr(doc.flags, "attendance_device_id_generated", False):
        old_val = None
        if hasattr(doc, "get_value_before_save"):
            old_val = doc.get_value_before_save("attendance_device_id")
        if not old_val and getattr(doc, "_doc_before_save", None):
            old_val = doc._doc_before_save.get("attendance_device_id")
        if not old_val and doc.name and frappe.db.exists("Employee", doc.name):
            old_val = frappe.db.get_value("Employee", doc.name, "attendance_device_id")

        if old_val and is_uuid(old_val):
            if str(doc.attendance_device_id or "").strip() != str(old_val).strip():
                frappe.throw(
                    _("Attendance Device ID cannot be modified once a UUID is assigned.")
                )


def enqueue_employee_sync(doc, method):
    """on_insert / on_update hook: enqueue background sync job.
    - Always syncs on create.
    - On update, syncs only if an API-relevant field changed since the last save.
    - Skips silently if no vendor is mapped or no relevant change."""
    if frappe.flags.in_migrate or frappe.flags.in_install or frappe.flags.in_patch:
        return

    vendor_name = _get_vendor_for_branch(doc.branch)
    if not vendor_name:
        return

    is_create = (method == "on_insert")
    modified_fields = None

    if not is_create:
        generated_contract_id = (
            doc.employment_type == "Contract"
            and getattr(doc.flags, "attendance_device_id_generated", False)
            and doc.get("vendor_last_sync_status") != SYNCED
        )
        if not generated_contract_id:
            old = doc.get_doc_before_save() if hasattr(doc, "get_doc_before_save") else getattr(doc, "_doc_before_save", None)
            if old:
                try:
                    vendor_config = frappe.get_doc("Biometric Vendor Configuration", vendor_name)
                    changed = get_changed_mapped_fields(doc, old, vendor_config)
                    if changed is not None and not changed:
                        return
                    if changed:
                        modified_fields = list(changed)
                except frappe.DoesNotExistError:
                    return
                except Exception as e:
                    _log_vendor_error(
                        title=f"Vendor sync enqueue check failed ({vendor_name}) - {doc.name}",
                        employee_name=doc.name,
                        error_message=f"{type(e).__name__}: {e}",
                        vendor_name=vendor_name,
                        traceback_str=frappe.get_traceback(),
                    )
                    return

    frappe.enqueue(
        "artem_hrms.vendor_integration.employee_sync.run_sync",
        queue="short",
        employee_name=doc.name,
        timeout=300,
        enqueue_after_commit=True,
        modified_fields=modified_fields,
    )


def _get_vendor_for_branch(branch_name):
    """Fetch assigned Biometric Vendor Configuration name for a given Branch."""
    if not branch_name or not frappe.db.has_column("Branch", "custom_biometric_vendor"):
        return None
    return frappe.db.get_value("Branch", branch_name, "custom_biometric_vendor")


def get_changed_mapped_fields(doc, old, vendor_config):
    """Return set of frappe_fields in vendor_config that changed between old and doc."""
    if not old:
        return None

    changed = set()
    mapped_fields = {row.frappe_field for row in vendor_config.payload_mappings if row.frappe_field}
    mapped_fields.add("branch")

    for field in mapped_fields:
        old_val = old.get(field)
        new_val = doc.get(field)
        old_str = "" if old_val is None else str(old_val).strip()
        new_str = "" if new_val is None else str(new_val).strip()
        if old_str != new_str:
            changed.add(field)

    # If employee_name changed, check if split name parts changed
    if str(doc.get("employee_name") or "").strip() != str(old.get("employee_name") or "").strip():
        old_first, old_mid, old_last = _split_name(old.get("employee_name"), old.get("first_name"), old.get("last_name"))
        new_first, new_mid, new_last = _split_name(doc.get("employee_name"), doc.get("first_name"), doc.get("last_name"))
        if old_first != new_first:
            changed.add("first_name")
        if old_mid != new_mid:
            changed.add("middle_name")
        if old_last != new_last:
            changed.add("last_name")
        changed.add("employee_name")

    return changed


def _api_fields_changed(doc, old, vendor_name):
    """Return True if any mapped field differs between old and new doc."""
    try:
        vendor_config = frappe.get_doc("Biometric Vendor Configuration", vendor_name)
    except frappe.DoesNotExistError:
        return False

    changed = get_changed_mapped_fields(doc, old, vendor_config)
    return bool(changed) if changed is not None else True


def run_sync(employee_name, retry_count=0, modified_fields=None):
    """Background worker: call Vendor API using dynamic payload and write result back.

    Isolates per-record and per-vendor failures so one misconfigured or failing
    vendor (such as missing credentials) logs the error and never aborts other syncs.
    """
    vendor_name = None
    try:
        try:
            employee = frappe.get_doc("Employee", employee_name)
        except frappe.DoesNotExistError:
            return {"status": "skipped", "employee": employee_name, "reason": "Employee does not exist"}

        vendor_name = _get_vendor_for_branch(employee.branch)
        if not vendor_name:
            msg = f"Branch '{employee.branch}' has no Biometric Vendor assigned. Sync skipped."
            return _fail_and_log(
                title=f"Vendor Sync Error: No Vendor Assigned ({employee_name})",
                employee_name=employee_name,
                error_message=msg,
                modified_fields=modified_fields,
            )

        try:
            vendor_config = frappe.get_doc("Biometric Vendor Configuration", vendor_name)
        except frappe.DoesNotExistError:
            msg = f"Configured vendor '{vendor_name}' does not exist. Sync skipped."
            return _fail_and_log(
                title=f"Vendor Sync Error: Missing Vendor '{vendor_name}' ({employee_name})",
                employee_name=employee_name,
                error_message=msg,
                vendor_name=vendor_name,
                modified_fields=modified_fields,
            )

        if not vendor_config.is_active:
            return {"status": "skipped", "employee": employee_name, "vendor": vendor_name, "reason": "Vendor is inactive"}

        _set_status(employee_name, PENDING)

        # Initial sync check:
        # If the employee was already synced, or already has a vendor ID / vendor UUID assigned,
        # then subsequent calls must call the update API. Creation API is never called a 2nd time.
        is_initial_synced = (
            employee.get("vendor_last_sync_status") == SYNCED
            or bool(employee.get("vendor_employee_id"))
            or bool(employee.get("vendor_uuid"))
        )
        is_update = bool(is_initial_synced)
        op_label = "Update API" if is_update else "Create API"
        endpoint_url, http_method = api.resolve_endpoint_spec(vendor_config, is_update=is_update)

        # Validate active auth mode & credentials before building/sending payload
        try:
            api.resolve_vendor_auth(vendor_config, is_update=is_update, validate_required=True)
        except api.VendorConfigurationError as cfg_err:
            return _fail_and_log(
                title=f"Vendor {op_label} Config Error ({vendor_name}) - {employee_name}",
                employee_name=employee_name,
                error_message=str(cfg_err),
                vendor_name=vendor_name,
                is_update=is_update,
                url=endpoint_url,
                method=http_method,
                modified_fields=modified_fields,
                traceback_str=frappe.get_traceback(),
            )

        # Build dynamic payload from vendor mapping child table
        try:
            payload = build_payload(
                employee,
                vendor_config,
                is_update=is_update,
                modified_fields=modified_fields if is_update else None,
            )
        except (ValueError, frappe.ValidationError) as val_err:
            return _fail_and_log(
                title=f"Vendor {op_label} Payload Error ({vendor_name}) - {employee_name}",
                employee_name=employee_name,
                error_message=str(val_err),
                vendor_name=vendor_name,
                is_update=is_update,
                url=endpoint_url,
                method=http_method,
                modified_fields=modified_fields,
                traceback_str=frappe.get_traceback(),
            )

        # Execute request via dynamic HTTP client
        try:
            status, body = api.send_vendor_request(vendor_config, payload, is_update=is_update)
        except (api.VendorConfigurationError, frappe.ValidationError) as cfg_err:
            return _fail_and_log(
                title=f"Vendor {op_label} Config Error ({vendor_name}) - {employee_name}",
                employee_name=employee_name,
                error_message=str(cfg_err),
                vendor_name=vendor_name,
                is_update=is_update,
                url=endpoint_url,
                method=http_method,
                payload=payload,
                modified_fields=modified_fields,
                traceback_str=frappe.get_traceback(),
            )
        except Exception as e:
            return _fail_and_log(
                title=f"Vendor {op_label} Network Error ({vendor_name}) - {employee_name}",
                employee_name=employee_name,
                error_message=f"Network/timeout error: {type(e).__name__}: {e}",
                vendor_name=vendor_name,
                is_update=is_update,
                url=endpoint_url,
                method=http_method,
                payload=payload,
                modified_fields=modified_fields,
                traceback_str=frappe.get_traceback(),
            )

        outcome = _handle_response(
            employee_name,
            status,
            body,
            retry_count,
            modified_fields=modified_fields,
            is_update=is_update,
            vendor_name=vendor_name,
            url=endpoint_url,
            method=http_method,
            payload=payload,
        )
        if outcome and outcome.get("status") == FAILED:
            return {
                "status": FAILED,
                "employee": employee_name,
                "vendor": vendor_name,
                "http_status": status,
                "reason": outcome.get("reason"),
            }
        return {"status": "processed", "employee": employee_name, "vendor": vendor_name, "http_status": status}

    except Exception as unexpected_err:
        err_msg = f"Unexpected vendor sync error ({vendor_name or 'Unknown'}): {type(unexpected_err).__name__}: {unexpected_err}"
        try:
            _mark_failed(employee_name, err_msg)
        except Exception:
            pass
        _log_vendor_error(
            title=f"Vendor Sync Unexpected Error ({vendor_name or 'Unknown'}) - {employee_name}",
            employee_name=employee_name,
            error_message=err_msg,
            vendor_name=vendor_name,
            modified_fields=modified_fields,
            traceback_str=frappe.get_traceback(),
        )
        return {"status": FAILED, "employee": employee_name, "vendor": vendor_name, "reason": err_msg}


@frappe.whitelist()
def sync_employees(employee_names=None):
    """Run vendor synchronization for multiple employees with per-record/per-vendor isolation.

    Failures on one vendor configuration or employee record are logged and recorded
    without halting the remaining employees or other vendors.
    """
    if isinstance(employee_names, str):
        import json
        try:
            employee_names = json.loads(employee_names)
        except ValueError:
            employee_names = [e.strip() for e in employee_names.split(",") if e.strip()]

    if not employee_names:
        employee_names = frappe.get_all(
            "Employee",
            filters={
                "status": "Active",
                "branch": ["is", "set"],
                "vendor_last_sync_status": ["!=", SYNCED],
            },
            pluck="name",
        )

    summary = {"total": len(employee_names), "processed": 0, "failed": 0, "skipped": 0, "errors": []}
    for emp_name in employee_names:
        try:
            res = run_sync(emp_name) or {}
            st = res.get("status")
            if st == FAILED:
                summary["failed"] += 1
                summary["errors"].append({
                    "employee": emp_name,
                    "vendor": res.get("vendor"),
                    "reason": res.get("reason"),
                })
            elif st == "skipped":
                summary["skipped"] += 1
            else:
                summary["processed"] += 1
        except Exception as e:
            summary["failed"] += 1
            err_msg = f"Unhandled sync error for {emp_name}: {type(e).__name__}: {e}"
            summary["errors"].append({"employee": emp_name, "reason": err_msg})
            frappe.log_error(title=f"Bulk vendor sync error for {emp_name}", message=frappe.get_traceback())

    return summary


def build_payload(doc, vendor_config, is_update=False, modified_fields=None):
    """Constructs the outgoing payload dictionary based on child table field mappings.
    - If is_update=True:
        Includes modified fields, any field marked is_mandatory=1, and the mandatory UUID (attendance_device_id).
    - If is_update=False:
        Includes all mapped fields and validates mandatory constraints.
    """
    payload = {}
    modified_set = set(modified_fields) if modified_fields is not None else None

    # Identify vendor key mapped to attendance_device_id
    uuid_vendor_key = "uuid"
    for row in vendor_config.payload_mappings:
        if row.frappe_field == "attendance_device_id" and row.vendor_key:
            uuid_vendor_key = row.vendor_key
            break

    # Mandatory UUID value from attendance_device_id or vendor_uuid
    uuid_val = doc.get("attendance_device_id") or doc.get("vendor_uuid")

    for row in vendor_config.payload_mappings:
        if not row.frappe_field or not row.vendor_key:
            continue

        # In update mode, skip fields that were not modified unless they are
        # attendance_device_id (UUID) or flagged is_mandatory=1
        is_mandatory = bool(getattr(row, "is_mandatory", 0)) and str(getattr(row, "is_mandatory", 0)) != "0"
        if is_update and modified_set is not None:
            if row.frappe_field != "attendance_device_id" and row.frappe_field not in modified_set and not is_mandatory:
                continue

        field_val = doc.get(row.frappe_field)

        # Handle Outgoing Branch normalization (DB with comma -> vendor payload without comma)
        if hasattr(row, "transform_value"):
            field_val = row.transform_value(field_val)
        elif row.frappe_field == "branch" and field_val:
            from artem_hrms.artem_hrms.doctype.biometric_vendor_payload_mapping.biometric_vendor_payload_mapping import (
                normalize_branch_name,
            )

            field_val = normalize_branch_name(field_val)

        if row.frappe_field == "custom_administrative_officer" and field_val:
            field_val = frappe.db.get_value("Employee", field_val, "attendance_device_id")

        # Handle Name Split logic if dynamically mapped
        if row.frappe_field in ("first_name", "middle_name", "last_name"):
            first, middle, last = _split_name(doc.employee_name, doc.first_name, doc.last_name)
            if row.frappe_field == "first_name":
                field_val = first
            elif row.frappe_field == "middle_name":
                field_val = middle
            elif row.frappe_field == "last_name":
                field_val = last

        # Check mandatory requirement (only enforce on initial creation)
        if not is_update:
            if (field_val is None or field_val == "") and row.is_mandatory:
                raise ValueError(
                    f"Missing required field '{row.frappe_field}' mapped to vendor key '{row.vendor_key}'."
                )

        if field_val is not None and field_val != "":
            payload[row.vendor_key] = str(field_val) if isinstance(field_val, (dt.date, dt.datetime)) else field_val

    # Ensure mandatory UUID is present on update
    if is_update:
        if not uuid_val:
            raise ValueError(
                _("Attendance Device ID (UUID) is required for vendor update request.")
            )
        payload[uuid_vendor_key] = str(uuid_val)

    return payload


def _split_name(employee_name, first_name, last_name):
    if first_name and last_name:
        parts = (employee_name or "").split()
        middle_parts = [p for p in parts if p != first_name and p != last_name]
        return first_name, " ".join(middle_parts), last_name
    if first_name:
        return first_name, "", ""
    if last_name:
        return "", "", last_name
    parts = (employee_name or "").split()
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0], "", ""
    if len(parts) == 2:
        return parts[0], "", parts[1]
    return parts[0], " ".join(parts[1:-1]), parts[-1]


def _handle_response(
    employee_name,
    status,
    body,
    retry_count,
    modified_fields=None,
    is_update=False,
    vendor_name=None,
    url=None,
    method=None,
    payload=None,
):
    op_label = "Update API" if is_update else "Create API"

    if status in (200, 201):
        data = body.get("data") if (isinstance(body, dict) and "data" in body) else body
        if isinstance(data, list) and len(data) > 0:
            data = data[0]
        elif not isinstance(data, dict):
            data = {}

        sync_time = now_datetime()
        if isinstance(data, dict) and data.get("updated_at"):
            try:
                from frappe.utils import get_datetime
                sync_time = get_datetime(data["updated_at"])
            except Exception:
                sync_time = now_datetime()

        update_values = {
            "vendor_last_sync_status": SYNCED,
            "vendor_last_sync_at": sync_time,
            "vendor_last_error": "",
        }
        # Only overwrite identifiers if returned in the response
        resp_emp_id = data.get("employee_id", data.get("id"))
        if resp_emp_id:
            update_values["vendor_employee_id"] = str(resp_emp_id)

        resp_uuid = data.get("uuid")
        if resp_uuid:
            update_values["vendor_uuid"] = str(resp_uuid)

        frappe.db.set_value(
            "Employee",
            employee_name,
            update_values,
            update_modified=False,
        )
        frappe.db.commit()
        return {"status": SYNCED}

    common_ctx = dict(
        employee_name=employee_name,
        vendor_name=vendor_name,
        is_update=is_update,
        url=url,
        method=method,
        payload=payload,
        http_status=status,
        response_body=body,
        modified_fields=modified_fields,
    )

    if status == 422:
        return _fail_and_log(
            title=f"Vendor {op_label} HTTP 422 Validation Error ({vendor_name or 'Vendor'}) - {employee_name}",
            error_message=_format_422(body),
            **common_ctx,
        )

    if status in (401, 403):
        return _fail_and_log(
            title=f"Vendor {op_label} HTTP {status} Auth Error ({vendor_name or 'Vendor'}) - {employee_name}",
            error_message=f"Vendor Authentication Failed (HTTP {status}). Check credentials in Biometric Vendor Configuration.",
            **common_ctx,
        )

    if status == 429:
        if retry_count >= MAX_429_RETRIES:
            return _fail_and_log(
                title=f"Vendor {op_label} HTTP 429 Rate Limit Exhausted ({vendor_name or 'Vendor'}) - {employee_name}",
                error_message=f"Rate limited (429) after {retry_count} retries. Manual intervention needed.",
                **common_ctx,
            )

        _log_vendor_error(
            title=f"Vendor {op_label} HTTP 429 Retry #{retry_count + 1} ({vendor_name or 'Vendor'}) - {employee_name}",
            error_message=f"Rate limited (HTTP 429) on attempt {retry_count + 1}; scheduling retry.",
            **common_ctx,
        )
        _retry_with_delay(employee_name, retry_count, modified_fields=modified_fields)
        return {"status": PENDING}

    raw_msg = body.get("message", body.get("raw", "")) if isinstance(body, dict) else str(body)
    return _fail_and_log(
        title=f"Vendor {op_label} HTTP {status} Error ({vendor_name or 'Vendor'}) - {employee_name}",
        error_message=f"Vendor returned HTTP {status}. {raw_msg}".strip(),
        **common_ctx,
    )


def _format_422(body):
    if not isinstance(body, dict):
        return f"422: Validation Error - {body}"

    errors = body.get("errors") or []
    lines = [f"422: {body.get('message', 'Validation error')}"]
    
    if isinstance(errors, list):
        for err in errors:
            if isinstance(err, dict):
                idx = err.get("index", "?")
                name = err.get("full_name", "?")
                field_errors = err.get("errors", {}) or {}
                for field, messages in field_errors.items():
                    msg_str = ", ".join(messages) if isinstance(messages, list) else str(messages)
                    lines.append(f"Row {idx} ({name}): {field}: {msg_str}")
    elif isinstance(errors, dict):
        for field, messages in errors.items():
            msg_str = ", ".join(messages) if isinstance(messages, list) else str(messages)
            lines.append(f"{field}: {msg_str}")

    return "\n".join(lines) if len(lines) > 1 else lines[0]


def _retry_with_delay(employee_name, retry_count, modified_fields=None):
    if enqueue_at:
        eta = dt.datetime.now() + dt.timedelta(seconds=RETRY_DELAY_SECONDS)
        enqueue_at(
            eta,
            "artem_hrms.vendor_integration.employee_sync.run_sync",
            queue="long",
            job_id=f"vendor-429-{employee_name}-{retry_count}",
            employee_name=employee_name,
            retry_count=retry_count + 1,
            modified_fields=modified_fields,
        )
    else:
        frappe.enqueue(
            "artem_hrms.vendor_integration.employee_sync.run_sync",
            queue="long",
            job_id=f"vendor-429-{employee_name}-{retry_count}",
            employee_name=employee_name,
            enqueue_after_commit=True,
            retry_count=retry_count + 1,
            modified_fields=modified_fields,
            timeout=300,
        )


def _set_status(employee_name, status):
    frappe.db.set_value(
        "Employee",
        employee_name,
        {
            "vendor_last_sync_status": status,
        },
        update_modified=False,
    )
    frappe.db.commit()


def _log_vendor_error(
    title,
    employee_name,
    error_message,
    vendor_name=None,
    is_update=False,
    url=None,
    method=None,
    payload=None,
    http_status=None,
    response_body=None,
    modified_fields=None,
    traceback_str=None,
):
    """Persist detailed vendor API sync errors (Update / Create) to the Frappe Error Log DocType."""
    try:
        details = {
            "operation": "Employee Update API" if is_update else "Employee Creation API",
            "is_update": bool(is_update),
            "employee": employee_name,
            "vendor": vendor_name,
            "endpoint_url": url,
            "http_method": method,
            "http_status": http_status,
            "modified_fields": list(modified_fields) if modified_fields is not None else None,
            "error_message": error_message,
            "request_payload": payload,
            "response_body": response_body,
        }
        if traceback_str:
            details["traceback"] = traceback_str

        if hasattr(frappe, "as_json"):
            message_str = frappe.as_json(details, indent=2)
        else:
            message_str = json.dumps(details, indent=2, default=str)

        safe_title = str(title)[:140]
        try:
            frappe.log_error(
                title=safe_title,
                message=message_str,
                reference_doctype="Employee" if employee_name else None,
                reference_name=employee_name or None,
            )
        except TypeError:
            frappe.log_error(title=safe_title, message=message_str)

        if hasattr(frappe, "db") and hasattr(frappe.db, "commit"):
            frappe.db.commit()
    except Exception:
        pass


def _fail_and_log(
    title,
    employee_name,
    error_message,
    vendor_name=None,
    is_update=False,
    url=None,
    method=None,
    payload=None,
    http_status=None,
    response_body=None,
    modified_fields=None,
    traceback_str=None,
):
    """Mark Employee sync status as Failed and record a detailed entry in Error Log."""
    try:
        _mark_failed(employee_name, error_message)
    except Exception:
        pass
    _log_vendor_error(
        title=title,
        employee_name=employee_name,
        error_message=error_message,
        vendor_name=vendor_name,
        is_update=is_update,
        url=url,
        method=method,
        payload=payload,
        http_status=http_status,
        response_body=response_body,
        modified_fields=modified_fields,
        traceback_str=traceback_str,
    )
    return {
        "status": FAILED,
        "employee": employee_name,
        "vendor": vendor_name,
        "http_status": http_status,
        "reason": error_message,
    }


def _mark_failed(employee_name, error_message):
    frappe.db.set_value(
        "Employee",
        employee_name,
        {
            "vendor_last_sync_status": FAILED,
            "vendor_last_error": error_message,
        },
        update_modified=False,
    )
    frappe.db.commit()