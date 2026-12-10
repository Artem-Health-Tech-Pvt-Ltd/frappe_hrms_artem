import json
import requests
from requests.auth import HTTPBasicAuth

from .constants import (
    AUTH_API_KEY,
    AUTH_BASIC,
    AUTH_BEARER,
    AUTH_NONE,
    REQUEST_TIMEOUT_SECONDS,
)


class VendorConfigurationError(ValueError):
    """Raised when a Biometric Vendor Configuration record is missing required settings or credentials."""


AUTH_SECTION_FIELDS = {
    "create": {
        "section_label": "Employee Creation API",
        "auth_type": ("auth_type", "Auth Type"),
        "token": ("token", "Token"),
        "username": ("username", "Username"),
        "password": ("password", "Password"),
        "api_key": ("api_key", "API Key"),
        "api_secret": ("api_secret", "API Secret"),
        "custom_headers": ("custom_headers", "Custom Headers (JSON)"),
    },
    "update": {
        "section_label": "Employee Update API",
        "auth_type": ("update_auth_type", "Update Auth Type"),
        "token": ("update_token", "Update Token"),
        "username": ("update_username", "Update Username"),
        "password": ("update_password", "Update Password"),
        "api_key": ("update_api_key", "Update API Key"),
        "api_secret": ("update_api_secret", "Update API Secret"),
        "custom_headers": ("update_custom_headers", "Update Custom Headers (JSON)"),
    },
}

PASSWORD_FIELDS = (
    "token",
    "password",
    "api_secret",
    "update_token",
    "update_password",
    "update_api_secret",
)

# Maps each Password field to (auth_type_fieldname, active_when_auth_type)
SECRET_FIELD_MODES = {
    "token": ("auth_type", AUTH_BEARER),
    "password": ("auth_type", AUTH_BASIC),
    "api_secret": ("auth_type", AUTH_API_KEY),
    "update_token": ("update_auth_type", AUTH_BEARER),
    "update_password": ("update_auth_type", AUTH_BASIC),
    "update_api_secret": ("update_auth_type", AUTH_API_KEY),
}


def _get_field_value(doc, fieldname):
    if isinstance(doc, dict):
        return doc.get(fieldname)
    return getattr(doc, fieldname, None)


def is_secret_field_active(doc, fieldname):
    """Return True if a Password field belongs to the currently selected auth mode."""
    rule = SECRET_FIELD_MODES.get(fieldname)
    if not rule:
        return True
    auth_type_field, expected_mode = rule
    current_mode = (_get_field_value(doc, auth_type_field) or "").strip()
    return current_mode == expected_mode


def safe_get_password(doc, fieldname):
    """Read a Password field without raising if the secret is optional or unset.

    If a user explicitly cleared a previously masked password field during an active save,
    returns None rather than reading the soon-to-be-deleted value from __Auth.
    """
    raw = _get_field_value(doc, fieldname)

    # Check if the user intentionally cleared a visible masked password on save
    if not raw and hasattr(doc, "get_doc_before_save"):
        old_doc = doc.get_doc_before_save()
        if old_doc and _get_field_value(old_doc, fieldname) and is_secret_field_active(doc, fieldname):
            return None

    if hasattr(doc, "get_password"):
        try:
            val = doc.get_password(fieldname, raise_exception=False)
            return val or None
        except TypeError:
            # Compatibility fallback for test doubles that accept only (fieldname)
            try:
                val = doc.get_password(fieldname)
                return val or None
            except Exception:
                return None
        except Exception:
            return None

    if raw and set(str(raw)) != {"*"}:
        return raw
    return None


def _vendor_label(vendor_config):
    return (
        _get_field_value(vendor_config, "name")
        or _get_field_value(vendor_config, "vendor_name")
        or "<Unnamed>"
    )


def _missing_credential_message(vendor_name, section_label, auth_type, missing_fields):
    fields_text = ", ".join(missing_fields)
    return (
        f"Missing required credential field(s) {fields_text} for {section_label} "
        f"({auth_type}) on Biometric Vendor Configuration '{vendor_name}'. "
        f"Please fill and save {fields_text} on Biometric Vendor Configuration '{vendor_name}'."
    )


def resolve_vendor_auth(vendor_config, is_update=False, section=None, validate_required=True):
    """Resolve HTTP auth strategy and headers strictly according to the active auth mode.

    Skips credential lookups completely when authentication is No Auth / unset,
    and reads only the fields belonging to the configured auth mode.
    """
    if section is None:
        update_auth_configured = bool((_get_field_value(vendor_config, "update_auth_type") or "").strip())
        section = "update" if (is_update and update_auth_configured) else "create"

    spec = AUTH_SECTION_FIELDS[section]
    vendor_name = _vendor_label(vendor_config)
    section_label = spec["section_label"]
    auth_type_field = spec["auth_type"][0]
    auth_type = (_get_field_value(vendor_config, auth_type_field) or "").strip()

    # Branch 1: No Auth (or blank) -> skip all credential lookups
    if not auth_type or auth_type == AUTH_NONE:
        return {"section": section, "auth_type": AUTH_NONE, "headers": {}, "auth": None}

    # Branch 2: Bearer Token -> read ONLY token field
    if auth_type == AUTH_BEARER:
        token_field, token_label = spec["token"]
        token = safe_get_password(vendor_config, token_field)
        if not token:
            if validate_required:
                raise VendorConfigurationError(
                    _missing_credential_message(
                        vendor_name,
                        section_label,
                        auth_type,
                        [f"'{token_label}' ({token_field})"],
                    )
                )
            return {"section": section, "auth_type": auth_type, "headers": {}, "auth": None}
        return {
            "section": section,
            "auth_type": auth_type,
            "headers": {"Authorization": f"Bearer {token}"},
            "auth": None,
        }

    # Branch 3: Basic Auth -> read ONLY username and password fields
    if auth_type == AUTH_BASIC:
        user_field, user_label = spec["username"]
        pwd_field, pwd_label = spec["password"]
        username = (_get_field_value(vendor_config, user_field) or "").strip()
        password = safe_get_password(vendor_config, pwd_field)

        missing = []
        if not username:
            missing.append(f"'{user_label}' ({user_field})")
        if not password:
            missing.append(f"'{pwd_label}' ({pwd_field})")

        if missing:
            if validate_required:
                raise VendorConfigurationError(
                    _missing_credential_message(vendor_name, section_label, auth_type, missing)
                )
            return {"section": section, "auth_type": auth_type, "headers": {}, "auth": None}

        return {
            "section": section,
            "auth_type": auth_type,
            "headers": {},
            "auth": HTTPBasicAuth(username, password),
        }

    # Branch 4: API Key / Secret -> read ONLY api_key and optional api_secret
    if auth_type == AUTH_API_KEY:
        key_field, key_label = spec["api_key"]
        secret_field, _secret_label = spec["api_secret"]
        api_key = (_get_field_value(vendor_config, key_field) or "").strip()
        api_secret = safe_get_password(vendor_config, secret_field)

        if not api_key and validate_required:
            raise VendorConfigurationError(
                _missing_credential_message(
                    vendor_name,
                    section_label,
                    auth_type,
                    [f"'{key_label}' ({key_field})"],
                )
            )

        headers = {}
        if api_key:
            headers["X-API-Key"] = api_key
        if api_secret:
            headers["X-API-Secret"] = api_secret

        return {
            "section": section,
            "auth_type": auth_type,
            "headers": headers,
            "auth": None,
        }

    if validate_required:
        raise VendorConfigurationError(
            f"Unsupported auth type '{auth_type}' in {section_label} on Biometric Vendor Configuration '{vendor_name}'."
        )
    return {"section": section, "auth_type": auth_type, "headers": {}, "auth": None}


def resolve_endpoint_spec(vendor_config, is_update=False):
    """Return (url, method) for the active operation (Create vs Update) without throwing."""
    api_update_url = (_get_field_value(vendor_config, "api_update_url") or "").strip()
    api_base_url = (_get_field_value(vendor_config, "api_base_url") or "").strip()
    url = api_update_url if (is_update and api_update_url) else api_base_url

    update_http_method = (_get_field_value(vendor_config, "update_http_method") or "").strip()
    http_method = (_get_field_value(vendor_config, "http_method") or "POST").strip()
    method = (update_http_method if (is_update and update_http_method) else http_method).upper()
    return url, method


def send_vendor_request(vendor_config, payload, is_update=False):
    """Dynamically executes HTTP request to vendor API based on vendor configuration.
    Supports separate authentication sections for Employee Creation API and Employee Update API.

    Args:
        vendor_config (Document): Loaded 'Biometric Vendor Configuration' DocType instance.
        payload (dict or list): Prepared request body.
        is_update (bool): Flag indicating if this is an update request.

    Returns:
        tuple: (status_code, body) where body is parsed JSON or raw text response.
    """
    vendor_name = _vendor_label(vendor_config)
    url, method = resolve_endpoint_spec(vendor_config, is_update=is_update)

    if not url:
        missing_url_field = "'API Update URL' / 'API Base URL'" if is_update else "'API Base URL' (api_base_url)"
        raise VendorConfigurationError(
            f"Missing endpoint URL {missing_url_field} on Biometric Vendor Configuration '{vendor_name}'. "
            f"Please fill and save the endpoint URL on Biometric Vendor Configuration '{vendor_name}'."
        )

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    # Resolve active auth section and credentials cleanly
    auth_info = resolve_vendor_auth(vendor_config, is_update=is_update, validate_required=True)

    # Resolve custom headers (use update headers when configured or when update section is active)
    update_headers_str = _get_field_value(vendor_config, "update_custom_headers")
    if is_update and update_headers_str:
        custom_headers_str = update_headers_str
    elif auth_info["section"] == "update":
        custom_headers_str = update_headers_str
    else:
        custom_headers_str = _get_field_value(vendor_config, "custom_headers")

    # 1. Parse and apply Custom Headers (if configured)
    if custom_headers_str:
        try:
            custom_headers = json.loads(custom_headers_str)
            if isinstance(custom_headers, dict):
                headers.update(custom_headers)
        except (ValueError, TypeError):
            pass

    # 2. Apply Authentication headers & auth handler for the active mode
    headers.update(auth_info["headers"])
    auth = auth_info["auth"]

    # 3. Dispatch Request
    response = requests.request(
        method=method,
        url=url,
        json=payload,
        auth=auth,
        headers=headers,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )

    try:
        body = response.json()
    except ValueError:
        body = {"raw": response.text}

    return response.status_code, body