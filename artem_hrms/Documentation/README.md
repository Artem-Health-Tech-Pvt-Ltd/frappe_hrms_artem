# BMC HRMS (artem_hrms) — Complete Custom App Technical Documentation

> **Application Name:** `artem_hrms`  
> **Application Title:** BMC HRMS  
> **Target Framework:** Frappe Framework (v14 / v15) & Frappe HRMS  
> **Publisher:** Artem HealthTech  
> **License:** MIT  
> **Target Environment:** Brihanmumbai Municipal Corporation (BMC) Healthcare Institutions  

---

## Table of Contents
1. [App Architecture & Overview](#1-app-architecture--overview)
2. [Custom DocTypes & Data Models](#2-custom-doctypes--data-models)
   - [Biometric Vendor Configuration](#21-biometric-vendor-configuration)
   - [Biometric Vendor Payload Mapping](#22-biometric-vendor-payload-mapping)
   - [Care Provider Type](#23-care-provider-type)
   - [Ward](#24-ward)
   - [Custom Fields on Standard DocTypes](#25-custom-fields-on-standard-doctypes)
3. [Biometric Machine Ingestion Pipeline](#3-biometric-machine-ingestion-pipeline)
   - [Ingestion API Specification](#31-ingestion-api-specification)
   - [Multi-Tier Employee Matching Priority](#32-multi-tier-employee-matching-priority)
   - [Dynamic 24-Hour Alternating IN/OUT Sequencing](#33-dynamic-24-hour-alternating-inout-sequencing)
   - [Error Logging, Validation & Response Observability](#34-error-logging-validation--response-observability)
   - [Duplicate Punch Safeguards](#35-duplicate-punch-safeguards)
4. [Employee Synchronization & Vendor Integration Engine](#4-employee-synchronization--vendor-integration-engine)
   - [Attendance Device ID (UUID) Lifecycle & Freeze Logic](#41-attendance-device-id-uuid-lifecycle--freeze-logic)
   - [Sync-State Guard & Endpoint Routing](#42-sync-state-guard--endpoint-routing)
   - [Delta Payload Generation](#43-delta-payload-generation)
   - [Dynamic HTTP Client & Authentication Strategies](#44-dynamic-http-client--authentication-strategies)
   - [Asynchronous Queueing & Rate Limit (HTTP 429) Backoff](#45-asynchronous-queueing--rate-limit-http-429-backoff)
   - [Sync Status & Timestamp Tracking](#46-sync-status--timestamp-tracking)
5. [Document Events, Overrides & Lifecycle Hooks](#5-document-events-overrides--lifecycle-hooks)
   - [Hooks Registration Overview (`hooks.py`)](#51-hooks-registration-overview-hookspy)
   - [Web Check-in Restriction by Branch](#52-web-check-in-restriction-by-branch)
   - [Branch Name Normalization Engine](#53-branch-name-normalization-engine)
   - [Administrative Officer Permission Manager](#54-administrative-officer-permission-manager)
   - [Controller Class Overrides](#55-controller-class-overrides)
6. [Daily Attendance Processing & Scheduled Tasks](#6-daily-attendance-processing--scheduled-tasks)
   - [Daily Lookback Attendance Job](#61-daily-lookback-attendance-job)
   - [Attendance Status Resolution Matrix](#62-attendance-status-resolution-matrix)
   - [Dynamic Duration Balance (Late Arrival & Early Out)](#63-dynamic-duration-balance-late-arrival--early-out)
   - [Historical Attendance Processing & UI Controls](#64-historical-attendance-processing--ui-controls)
7. [SSO, Authentication & Master Sync APIs](#7-sso-authentication--master-sync-apis)
   - [HMIS Employee Master Synchronization](#71-hmis-employee-master-synchronization)
   - [Passwordless Custom Authentication](#72-passwordless-custom-authentication)
   - [Helpdesk SSO Redirection](#73-helpdesk-sso-redirection)
   - [Desk UI Security & Navbar Filter Override](#74-desk-ui-security--navbar-filter-override)
   - [Desk Workspace Auto-Navigation](#75-desk-workspace-auto-navigation)
8. [Custom Reports & Analytics Engine](#8-custom-reports--analytics-engine)
   - [Attendance Report](#81-attendance-report)
   - [Attendance Source Report](#82-attendance-source-report)
   - [Effective Attendance Report (Contractual Staff)](#83-effective-attendance-report-contractual-staff)
   - [Monthly Attendance Report](#84-monthly-attendance-report)
   - [Real-Time Attendance Dashboard (Server Script API)](#85-real-time-attendance-dashboard-server-script-api)
9. [Database Patches, Workspaces & System Fixtures](#9-database-patches-workspaces--system-fixtures)

---

## 1. App Architecture & Overview

The `artem_hrms` app extends the standard Frappe HRMS solution to meet the rigorous administrative, operational, and architectural requirements of the Brihanmumbai Municipal Corporation (BMC) healthcare network (including major medical colleges, peripheral hospitals, and ward health centers).

### System Integration Landscape

```mermaid
flowchart TD
    subgraph Hardware["Biometric Hardware & Devices"]
        BD["Biometric Punch Devices / Machines"]
    end

    subgraph External["External BMC Systems"]
        HMIS["HMIS Master Portal"]
        HD["BMC Helpdesk"]
    end

    subgraph ArtemHRMS["BMC HRMS (artem_hrms App)"]
        subgraph Endpoints["REST API Endpoints"]
        API1["checkin_ingest<br/>(/api/method/artem_hrms.api.biometric.checkin_ingest)"]
        API2["sync_employee_master<br/>(/api/method/artem_hrms.api.sync_employee_master)"]
        API3["custom_login & login_to_helpdesk"]
        end

        subgraph IngestionEngine["Attendance & Ingestion Pipeline"]
        MFM["Multi-Field Identifier Matcher"]
        DYN["Dynamic 24h IN/OUT Log Sequencer"]
        SEC["Web Checkin Restriction Guard"]
        ATT["Daily Attendance Processing Engine (tasks.py)"]
        end

        subgraph VendorSync["Vendor Integration Engine"]
        GEN["UUID Generator & Freeze Logic"]
        SSG["Sync-State Guard (Create vs Update)"]
        DEL["Delta Payload Builder"]
        VCL["Dynamic HTTP Vendor Client (api.py)"]
        end

        subgraph Storage["Frappe / MariaDB Data Models"]
        DOC_EMP["tabEmployee"]
        DOC_CHK["tabEmployee Checkin"]
        DOC_ATT["tabAttendance"]
        DOC_CFG["tabBiometric Vendor Configuration"]
        DOC_ERR["tabError Log"]
        end
    end

    subgraph VendorCloud["Biometric Vendor Cloud API"]
        V_CREAT["Employee Creation API Endpoint"]
        V_UPDAT["Employee Update API Endpoint"]
    end

    BD -->|Punches JSON POST| API1
    HMIS -->|Master Sync Updates POST| API2
    HMIS -->|SSO Request| API3
    API3 -->|One-Time Key Redirect| HD

    API1 --> MFM --> DYN --> DOC_CHK
    DOC_CHK --> ATT --> DOC_ATT
    API2 --> DOC_EMP

    DOC_EMP -->|on_insert / on_update| GEN --> SSG --> DEL --> VCL
    VCL -->|Initial Sync POST| V_CREAT
    VCL -->|Delta Sync PUT/PATCH/POST| V_UPDAT
```

---

## 2. Custom DocTypes & Data Models

### 2.1 Biometric Vendor Configuration
- **Path:** `artem_hrms/doctype/biometric_vendor_configuration/`
- **Module:** `Artem Hrms`
- **Purpose:** Centralized, multi-vendor endpoint and credential management for biometric synchronization. Configured per branch.

#### Key Fields & Configuration Structure

| Field Name | Type | Section | Description |
| :--- | :--- | :--- | :--- |
| `vendor_name` | Data | Basic Details | Primary identifier / vendor name. |
| `is_active` | Check | Basic Details | Master toggle to enable/disable syncing for this vendor. |
| `api_base_url` | Data | Endpoint Details | URL for **Employee Creation API**. |
| `http_method` | Select | Endpoint Details | HTTP method for Creation (`POST`, `PUT`, `PATCH`). |
| `api_update_url` | Data | Endpoint Details | URL for **Employee Update API**. |
| `update_http_method` | Select | Endpoint Details | HTTP method for Update (`POST`, `PUT`, `PATCH`). |
| `auth_type` | Select | Creation Auth | Authentication type: `No Auth`, `Bearer Token`, `Basic Auth`, `API Key / Secret`. |
| `token` | Password | Creation Auth | Bearer token for Creation. |
| `username` / `password` | Data / Password | Creation Auth | Basic Auth credentials for Creation. |
| `api_key` / `api_secret` | Data / Password | Creation Auth | Custom API Key / Secret headers for Creation. |
| `custom_headers` | Code (JSON) | Creation Auth | JSON string containing static HTTP headers sent on Creation. |
| `update_auth_type` | Select | Update Auth | Authentication type for Update API (independent of Creation). |
| `update_token` | Password | Update Auth | Bearer token for Update API. |
| `update_username` / `update_password` | Data / Password | Update Auth | Basic Auth credentials for Update API. |
| `update_api_key` / `update_api_secret` | Data / Password | Update Auth | Custom Key / Secret headers for Update API. |
| `update_custom_headers` | Code (JSON) | Update Auth | JSON string containing static HTTP headers sent on Update. |
| `payload_mappings` | Table | Mapping | Child table of `Biometric Vendor Payload Mapping`. |

#### Model Controller Logic (`biometric_vendor_configuration.py`)
1. **Secret Preservation (`preserve_existing_secrets`):** Prevents unrelated saves or auth-mode switches from wiping previously saved `__Auth` secrets via `ignore_save_passwords` and dummy mask restoration.
2. **Early Authentication Validation (`validate_auth_configurations`):** Branches by the selected `auth_type` (and `update_auth_type` when set) and validates only the required credentials for that mode immediately on form save (`VendorConfigurationError`). `No Auth` skips credential lookups completely.
3. **Mandatory Mapping Validation:** Asserts `payload_mappings` has at least one valid row.
4. **JSON Header Validation:** Tests both `custom_headers` and `update_custom_headers` with `json.loads()` and enforces dictionary root type.
5. **Key Uniqueness:** Asserts each `vendor_key` in the child table is strictly unique.
6. **Field Introspection:** Introspects Frappe `Employee` meta definitions to verify every `frappe_field` mapped exists on the DocType.

---

### 2.2 Biometric Vendor Payload Mapping
- **Path:** `artem_hrms/doctype/biometric_vendor_payload_mapping/`
- **Child DocType Of:** `Biometric Vendor Configuration`
- **Purpose:** Maps native Frappe fields on `Employee` to vendor-specific JSON payload keys.

| Field Name | Type | Description |
| :--- | :--- | :--- |
| `frappe_field` | Data | Fieldname on `Employee` (e.g., `attendance_device_id`, `employee_name`, `branch`). |
| `vendor_key` | Data | Target key in JSON body sent to vendor (e.g., `uuid`, `full_name`, `hospital_branch`). |
| `is_mandatory` | Check | If true, halts creation sync if field has no value on the Employee record. |

#### Transformation Rule
In `biometric_vendor_payload_mapping.py`, the `transform_value` method automatically normalizes outgoing Sion branch names (Frappe DB stores it with comma; outgoing vendor payload sends it without comma):
```python
BRANCH_MAPPING = {
    "Lokmanya Tilak Municipal Medical College and General Hospital, Sion": 
    "Lokmanya Tilak Municipal Medical College and General Hospital Sion"
}
```

---

### 2.3 Care Provider Type
- **Path:** `artem_hrms/doctype/care_provider_type/`
- **Purpose:** Master taxonomy categorizing healthcare personnel types (e.g., Doctors, Nursing Staff, Paramedics, Administrative Technicians, Support Staff).
- **Naming Rule:** By fieldname (`care_provider_type`).

---

### 2.4 Ward
- **Path:** `artem_hrms/doctype/ward/`
- **Purpose:** Physical and administrative municipal hospital wards / geographic divisions within BMC.
- **Naming Rule:** By fieldname (`ward`).

---

### 2.5 Custom Fields on Standard DocTypes

The app idempotently applies custom fields across standard Frappe/HRMS DocTypes via `vendor_integration/install.py` and `artem_hrms/custom/*.json`:

#### `Employee` DocType
- `attendance_device_id` (Data): Unique biometric identification key. Populated with UUID4 for Contract staff. Frozen once set.
- `vendor_employee_id` (Data, Read-Only): The remote vendor's primary database ID returned in the creation/update response.
- `vendor_uuid` (Data, Read-Only): The remote vendor's internal UUID.
- `vendor_last_sync_status` (Select, Read-Only): Status: `Not Synced`, `Pending`, `Synced`, `Failed`.
- `vendor_last_sync_at` (Datetime, Read-Only): Exact timestamp of successful synchronization with the vendor API.
- `vendor_last_error` (Text, Read-Only): Full stack trace or error response payload if vendor sync failed.
- `custom_aadhar_number` (Data): 12-digit national Aadhaar identifier used in fallback punch matching.
- `custom_administrative_officer` (Link -> Employee): Administrative Officer managing this employee.
- `custom_hod` (Link -> Employee): Head of Department managing this employee.
- `default_shift` (Link -> Shift Type): Default assigned shift pattern.
- `custom_monthly_grace_count` (Int): Grace period count for monthly late tracking.

#### `Branch` DocType
- `custom_biometric_vendor` (Link -> Biometric Vendor Configuration): Links the physical branch/hospital to its designated biometric vendor configuration.
- `custom_ward` (Link -> Ward): BMC administrative ward.
- `custom_care_provider_type` (Link -> Care Provider Type): Clinical facility categorization.
- `custom_restrict_web_checkin` (Check): When enabled, completely blocks web and mobile check-in for all employees assigned to this branch.

#### `Employee Checkin` DocType
- `custom_source` (Data): Source of punch record: `"Biometric"` or `"Web"`.
- `custom_branch` (Link -> Branch): Explicit branch linkage assigned at punch time.

#### `Attendance` DocType
- `custom_late_arrival_minutes` (Data): Late entry duration formatted as `HH:MM`.
- `custom_early_out_minutes` (Data): Early departure duration formatted as `HH:MM`.
- `custom_branch` (Link -> Branch): Branch fetched from employee record.

---

## 3. Biometric Machine Ingestion Pipeline

The biometric ingestion pipeline accepts raw punch streams from on-premise biometric controllers across BMC facilities and records them into `Employee Checkin`.

### 3.1 Ingestion API Specification
- **Method:** `POST`
- **Route:** `/api/method/artem_hrms.api.biometric.checkin_ingest`
- **Controller:** `artem_hrms/api/biometric.py`
- **Access:** Requires valid Frappe User Session or Token Header (`allow_guest=False`).

#### Request Payload
```json
{
  "device_id": "4",
  "punches": [
    {
      "user_id": "579729683790",
      "uuid": "b268237f-2217-46a5-b332-3fb4dc53b715",
      "timestamp": "2026-05-26 07:34:50",
      "punch_type": "IN"
    }
  ]
}
```

---

### 3.2 Multi-Tier Employee Matching Priority
Different biometric hardware firmware sends identifiers differently (some send vendor UUID, some send numeric badge numbers, others send Aadhaar or employee IDs). The ingestion engine resolves the employee using this deterministic priority waterfall:

```mermaid
flowchart TD
    START(["Incoming Punch (uuid, user_id)"]) --> Q1{"Is uuid present?"}

    Q1 -->|Yes| T1["1. Match uuid == Employee.attendance_device_id"]
    T1 -->|Found| SUCCESS(["Employee Resolved"])
    T1 -->|No match| T2["2. Match uuid == Employee.vendor_uuid"]
    T2 -->|Found| SUCCESS
    T2 -->|No match| Q2{"Is user_id present?"}

    Q1 -->|No| Q2
    Q2 -->|Yes| T3["3. Match user_id == Employee.attendance_device_id<br/>(Preserves 10/12-digit numeric IDs)"]
    T3 -->|Found| SUCCESS
    T3 -->|No match| T4["4. Match user_id == Employee.custom_aadhar_number"]
    T4 -->|Found| SUCCESS
    T4 -->|No match| T5["5. Match user_id == Employee.vendor_employee_id"]
    T5 -->|Found| SUCCESS
    T5 -->|No match| T6["6. Match user_id == Employee.employee_number"]
    T6 -->|Found| SUCCESS
    T6 -->|No match| T7["7. Match user_id == Employee.name (DocName / ID)"]
    T7 -->|Found| SUCCESS
    T7 -->|No match| FAIL(["No Match: Record Skipped with Reason"])

    Q2 -->|No| FAIL
```

---

### 3.3 Dynamic 24-Hour Alternating IN/OUT Sequencing
To prevent punch misclassification caused by vendor machine misconfiguration:
1. **24-Hour Window:** Evaluated strictly from `00:00:00` to `23:59:59` of the punch date.
2. **Alternating Parity:**
   - **Odd-numbered log of the day** (1st, 3rd, 5th...) $\rightarrow$ forced to **`IN`**.
   - **Even-numbered log of the day** (2nd, 4th, 6th...) $\rightarrow$ forced to **`OUT`**.
3. **Midnight Reset:** Counters reset to zero every midnight.
4. **Universal Parity:** Applies across all channels—biometric machines, web portal check-in, and manual entries share the same chronological sequence.
5. **Vendor Override:** Overrides any incoming `punch_type` sent by vendor hardware.

---

### 3.4 Error Logging, Validation & Response Observability
The ingestion engine never fails silently. Any invalid, skipped, or duplicate record produces:
1. An explicit **Frappe Error Log** entry immediately committed via `frappe.db.commit()`.
2. An itemized `"reason"` string inside each punch item in the API response.
3. A top-level aggregated `"skipped_reasons"` summary list.

#### Example API Response
```json
{
  "status": "ok",
  "device_id": "4",
  "total_received": 1,
  "inserted": 0,
  "skipped": 1,
  "skipped_reasons": [
    "No employee found matching uuid='b268237f-2217-46a5-b332-3fb4dc53b715' or user_id='579729683790'. Evaluated [attendance_device_id='b268237f-2217-46a5-b332-3fb4dc53b715', vendor_uuid='b268237f-2217-46a5-b332-3fb4dc53b715', attendance_device_id='579729683790', custom_aadhar_number='579729683790', vendor_employee_id='579729683790', employee_number='579729683790', name='579729683790'], but no matching Employee record exists in the system."
  ],
  "results": [
    {
      "user_id": "579729683790",
      "uuid": "b268237f-2217-46a5-b332-3fb4dc53b715",
      "timestamp": "2026-05-26 07:34:50",
      "status": "skipped",
      "reason": "No employee found matching uuid='b268237f-2217-46a5-b332-3fb4dc53b715' or user_id='579729683790'. Evaluated [...], but no matching Employee record exists in the system.",
      "message": "No employee found matching uuid='b268237f-2217-46a5-b332-3fb4dc53b715' or user_id='579729683790'...",
      "searched_fields": [
        "attendance_device_id='b268237f-2217-46a5-b332-3fb4dc53b715'",
        "vendor_uuid='b268237f-2217-46a5-b332-3fb4dc53b715'",
        "attendance_device_id='579729683790'",
        "custom_aadhar_number='579729683790'",
        "vendor_employee_id='579729683790'",
        "employee_number='579729683790'",
        "name='579729683790'"
      ]
    }
  ]
}
```

#### Validation & Guard Rules
- **Status Check:** Employees with status other than `"Active"` are skipped with error: `"Employee '<ID>' (<Name>) has status '<status>'. Check-in is permitted only for Active employees."`
- **Relieving Date Check:** Punches timestamped after an employee's `relieving_date` are rejected: `"Check-in not allowed: Employee '<ID>' was relieved on <date>."`

---

### 3.5 Duplicate Punch Safeguards
Before creating any `Employee Checkin`, the engine queries:
1. `employee` + `time` + `device_id` match.
2. `employee` + `time` match (cross-device duplicate).

If matched, the record is skipped, logged to `Error Log`, and reported in the API response with the conflicting `existing_checkin_id`.

---

## 4. Employee Synchronization & Vendor Integration Engine

Whenever employees are hired or updated in Frappe, they must be registered in the external biometric vendor's database so machines recognize their credentials.

### 4.1 Attendance Device ID (UUID) Lifecycle & Freeze Logic

- **Auto-Generation:** For `employment_type == "Contract"`, if `attendance_device_id` is empty, `ensure_attendance_device_id` generates a new standard UUID4:
  ```python
  doc.attendance_device_id = str(uuid.uuid4())
  ```
- **Freeze Enforcement (Backend):** Once a valid 36-character UUID is assigned, the backend forbids modification in `doc_events/employee.py` and `vendor_integration/employee_sync.py`:
  ```python
  if old_val and is_uuid(old_val):
      if str(doc.attendance_device_id or "").strip() != str(old_val).strip():
          frappe.throw(_("Attendance Device ID cannot be modified once a UUID is assigned."))
  ```
- **Preservation of Numeric Values:** Existing 10- or 12-digit numeric device IDs (e.g. legacy RFID or biometric badge numbers) are **not** frozen and remain editable.
- **Client-Side Lock (`public/js/employee.js`):** The Desk form tests `attendance_device_id` against a standard UUID regex on `refresh` and `attendance_device_id` changes:
  ```javascript
  const uuidRegex = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  if (uuidRegex.test(String(frm.doc.attendance_device_id).trim())) {
      frm.set_df_property("attendance_device_id", "read_only", 1);
  } else {
      frm.set_df_property("attendance_device_id", "read_only", 0);
  }
  ```

---

### 4.2 Sync-State Guard & Endpoint Routing

To prevent duplicate employee entries on vendor servers:

```mermaid
flowchart TD
    HOOK["Employee on_insert or on_update"] --> BCHK{"Branch has Biometric Vendor?"}
    BCHK -->|No| STOP(["Sync Skipped"])
    BCHK -->|Yes| EVAL["Evaluate Sync State"]

    EVAL --> Q{"Is Employee already synced?<br/>(vendor_last_sync_status == 'Synced'<br/>OR vendor_employee_id present<br/>OR vendor_uuid present)"}

    Q -->|No| CREAT["ROUTE: Employee Creation API<br/>URL: api_base_url<br/>Payload: Full Mapped Fields<br/>Auth: Creation Auth Section"]
    Q -->|Yes| UPDAT["ROUTE: Employee Update API<br/>URL: api_update_url<br/>Payload: Delta Fields + Mandatory UUID<br/>Auth: Update Auth Section"]

    CREAT --> CALL["Execute HTTP Request via api.py"]
    UPDAT --> CALL
```

The system **never calls the Creation API a second time** for an already-synced employee.

---

### 4.3 Delta Payload Generation

When an already-synced employee changes:
1. `get_changed_mapped_fields(doc, old, vendor_config)` calculates the exact difference between the previous and new documents.
2. If no vendor-mapped fields changed, the sync job returns immediately without making an HTTP call.
3. If mapped fields changed, `build_payload(doc, vendor_config, is_update=True, modified_fields=changed)` builds a delta payload:
   - Includes **modified fields**.
   - **Always includes fields marked `is_mandatory=1`** in `Payload Mappings`.
   - **Always includes the mandatory UUID** (`attendance_device_id`).
   - Automatically handles name splitting (`first_name`, `middle_name`, `last_name`).
   - Resolves administrative officer device IDs.

#### Example Payloads

**1. Creation Payload (Full):**
```json
{
  "uuid": "b268237f-2217-46a5-b332-3fb4dc53b715",
  "employee_id": "HR-EMP-00124",
  "first_name": "Ramesh",
  "last_name": "Patil",
  "branch": "Lokmanya Tilak Municipal Medical College and General Hospital Sion",
  "department": "Cardiology",
  "designation": "Staff Nurse"
}
```

**2. Update Payload (Delta Only):**
```json
{
  "uuid": "b268237f-2217-46a5-b332-3fb4dc53b715",
  "branch": "KEM Hospital, Parel",
  "department": "Emergency Medicine"
}
```

---

### 4.4 Dynamic HTTP Client & Authentication Strategies

The HTTP client in `vendor_integration/api.py` dynamically dispatches requests:

1. **Mode-Branched Auth Resolution (`resolve_vendor_auth`):**
   - Inspects the active `auth_type` (`update_auth_type` when `is_update=True` and configured, otherwise `auth_type`) **before** touching any Password fields.
   - `No Auth` / unset skips all `get_password` lookups completely.
   - Requests secrets with `raise_exception=False` (`safe_get_password`), raising a descriptive `VendorConfigurationError` naming the exact missing field and `Biometric Vendor Configuration` record if a required credential is unset.
2. **Supported Authentication Methods:**
   - `Bearer Token` $\rightarrow$ requires `token`/`update_token`; sets `Authorization: Bearer <token>`
   - `Basic Auth` $\rightarrow$ requires `username`/`update_username` and `password`/`update_password`; sets `requests.auth.HTTPBasicAuth(username, password)`
   - `API Key / Secret` $\rightarrow$ requires `api_key`/`update_api_key` and reads optional `api_secret`/`update_api_secret` without crashing if unset; sets `X-API-Key` / `X-API-Secret`
   - `No Auth` $\rightarrow$ Clean headers without auth tokens or credential lookups.
3. **Failure Isolation (`employee_sync.py`):** Per-record and per-vendor errors (such as missing credentials on a single vendor) are logged to `Error Log`, marked `Failed` on the affected `Employee` record, and never halt remaining syncs (`run_sync` / `sync_employees`).
4. **Dynamic Custom Headers:** Merges any JSON object defined in `custom_headers` or `update_custom_headers`.
5. **Timeout:** Enforces a strict 30-second network timeout.

---

### 4.5 Asynchronous Queueing & Rate Limit (HTTP 429) Backoff

- **Queue Isolation:** Handled through Frappe background workers (`queue="short"` for initial trigger, `queue="long"` for retries) with `enqueue_after_commit=True`.
- **429 Rate-Limit Handling:**
  - If the vendor responds with HTTP 429, the system triggers `_retry_with_delay`.
  - Max retries: `MAX_429_RETRIES = 3`.
  - Retry delay: `RETRY_DELAY_SECONDS = 60`.
  - Uses `frappe.utils.background_jobs.enqueue_at` with ETA for jitter-free exponential backoff.

---

### 4.6 Sync Status & Timestamp Tracking

When the vendor API responds:
- **HTTP 200/201 (Success):**
  - Updates `vendor_last_sync_status = "Synced"`.
  - Sets `vendor_last_sync_at` to the vendor's `updated_at` or current UTC/local timestamp.
  - Clears `vendor_last_error`.
  - Stores returned `vendor_employee_id` and `vendor_uuid`.
  - Executes immediate `frappe.db.commit()`.
- **HTTP 422 (Validation Error):** Formats detailed field-level validation errors from vendor JSON into `vendor_last_error` and persists a full `Error Log` entry.
- **HTTP 401/403 (Auth Failure):** Marks `vendor_last_sync_status = "Failed"` with `"Vendor Authentication Failed. Check credentials in Biometric Vendor Configuration."` and logs the full request/response context to `Error Log`.
- **All Failures (`_fail_and_log` / `_log_vendor_error`):** Every failure in either `Employee Update API` or `Employee Creation API` (missing vendor, config/auth errors, payload errors, network/timeout errors, HTTP 422/401/403/429/4xx/5xx, or unexpected exceptions) writes a structured JSON entry to the Frappe **Error Log** list (`reference_doctype="Employee"`, `reference_name=<employee>`) containing the operation type, vendor name, endpoint URL, HTTP method, status code, `modified_fields`, request payload, response body, and traceback.

---

## 5. Document Events, Overrides & Lifecycle Hooks

### 5.1 Hooks Registration Overview (`hooks.py`)

```python
doc_events = {
    "Employee": {
        "validate": "artem_hrms.vendor_integration.employee_sync.ensure_attendance_device_id",
        "on_insert": "artem_hrms.vendor_integration.employee_sync.enqueue_employee_sync",
        "on_update": [
            "artem_hrms.doc_events.employee.update_administrative_officer_permissions",
            "artem_hrms.vendor_integration.employee_sync.enqueue_employee_sync",
        ],
    },
    "Employee Checkin": {
        "validate": "artem_hrms.doc_events.employee_checkin.employee_validation",
        "before_insert": "artem_hrms.doc_events.employee_checkin.restrict_web_checkin",
    }
}

override_doctype_class = {
    "Department": "artem_hrms.doc_events.department.CustomDepartment",
    "Employee Checkin": "artem_hrms.doc_events.employee_checkin.CustomEmployeeCheckin",
}

scheduler_events = {
    "daily": [
        "artem_hrms.tasks.daily_attendance_sync"
    ]
}
```

---

### 5.2 Web Check-in Restriction by Branch

Branches equipped with biometric devices can disable web check-in to prevent remote attendance spoofing:

1. **Branch Configuration:** Enabled via `Branch.custom_restrict_web_checkin = 1`.
2. **Backend Enforcement (`restrict_web_checkin`):**
   - If `custom_source == "Biometric"`, check-in is allowed.
   - For all other sources (web form, mobile app, generic API), if the employee's branch has web check-in disabled, it throws a Frappe validation exception.
3. **Frontend Enforcement (`public/js/employee_checkin.js`):**
   - **Route Interception:** Intercepts `frappe.set_route("Form", "Employee Checkin", "new")` and browser `hashchange` events.
   - **Button Replacement:** Replaces the primary "+ Add Employee Checkin" button on the list view with a disabled action.
   - **User Redirection:** Displays an alert (*"Your branch does not allow web check-ins. Please use the biometric device to mark attendance"*) and redirects the user back to the list view.

---

### 5.3 Branch Name Normalization Engine

In municipal records, Sion Hospital is written both with and without a comma. The normalization engines ensure consistency in both directions:
- **Inbound Check-ins (`doc_events/employee_checkin.py`):** Converts no-comma `"Lokmanya Tilak Municipal Medical College and General Hospital Sion"` $\rightarrow$ DB `"Lokmanya Tilak Municipal Medical College and General Hospital, Sion"` on incoming check-ins and `Employee Checkin` form inserts.
- **Outbound Vendor Payloads (`biometric_vendor_payload_mapping.py` / `vendor_integration/employee_sync.py`):** Converts DB `"Lokmanya Tilak Municipal Medical College and General Hospital, Sion"` $\rightarrow$ vendor `"Lokmanya Tilak Municipal Medical College and General Hospital Sion"`.

---

### 5.4 Administrative Officer Permission Manager
- **File:** `artem_hrms/doc_events/employee.py`
- **Method:** `update_administrative_officer_permissions`
- **Logic:** Whenever an employee's `custom_administrative_officer` changes:
  1. Identifies the previous AO and deletes their `User Permission` for this employee record.
  2. Identifies the new AO, retrieves their linked Frappe `User`, and inserts a new `User Permission` (`allow="Employee"`, `for_value=doc.name`, `apply_to_all_doctypes=1`).

---

### 5.5 Controller Class Overrides

#### `CustomDepartment` (`artem_hrms/doc_events/department.py`)
Overrides standard `Department` autonaming:
- Standard Frappe prefixes the company abbreviation (e.g., `Cardiology - BMC`).
- `CustomDepartment` autonames directly as `self.department_name` (`Cardiology`).

#### `CustomEmployeeCheckin` (`artem_hrms/doc_events/employee_checkin.py`)
Overrides `hrms.hr.doctype.employee_checkin.employee_checkin.EmployeeCheckin`:
- **Geofence Bypass:** If `custom_source == "Biometric"`, it bypasses `validate_distance_from_shift_location()` so biometric devices aren't checked against shift location GPS coordinates.
- **Log Parity Enforcement:** Ensures dynamic IN/OUT parity is evaluated during `validate` and `before_insert`.

---

## 6. Daily Attendance Processing & Scheduled Tasks

- **File:** `artem_hrms/tasks.py`
- **Hook:** `scheduler_events["daily"]`

### 6.1 Daily Lookback Attendance Job
Biometric punches may arrive with slight network delay. The daily cron job runs `run_daily_sync_background()`, which processes a rolling **3-day lookback window** (`today - 3`, `today - 2`, `today - 1`):
```python
def run_daily_sync_background():
    today_date = today()
    for i in range(3, 0, -1):
        target_date = add_days(today_date, -i)
        sync_attendance_for_date(target_date)
        frappe.db.commit()
```

---
 
### 6.2 Attendance Status Resolution Matrix

For each active contract employee on `target_date`:

| In Log Present? | Out Log Present? | Worked Hours Calculation | Final Status |
| :---: | :---: | :--- | :--- |
| **No** | **No** | `0.0` hours | **`Absent`** |
| **Yes** | **No** | Single punch $\rightarrow$ `0.0` hours | **`Half Day`** |
| **No** | **Yes** | Single punch $\rightarrow$ `0.0` hours | **`Half Day`** |
| **Yes** | **Yes** | $(Last\_OUT - First\_IN) \le 3.5$ hours | **`Half Day`** |
| **Yes** | **Yes** | $(Last\_OUT - First\_IN) > 3.5$ hours | **`Present`** |

*Note: Submitted `tabAttendance` records are updated via direct SQL queries to bypass `docstatus = 1` field-level locks, followed by cache clearing.*

---

### 6.3 Dynamic Duration Balance (Late Arrival & Early Out)

The algorithm calculates late entry and early exit minutes formatted as `HH:MM`:

1. **Shift Resolution:** Resolves active `Shift Assignment` on that date; falls back to `Employee.default_shift`.
2. **Grace Buffer Introspection:** Fetches grace parameters from `Shift Type`:
   - `begin_check_in_before_shift_start_time` (Early IN window)
   - `late_entry_grace_period` (Late grace minutes)
   - `early_exit_grace_period` (Early exit grace minutes)
3. **Late Arrival:**
   $$\text{Late Delta} = First\_IN - (\text{Shift Start} + \text{Late Grace})$$
4. **Dynamic Early Out Balance (Option B):**
   - If an employee arrives early ($First\_IN \le \text{Shift Start}$), their expected departure moves forward:
     $$\text{Expected End} = First\_IN + \text{Shift Duration}$$
   - Otherwise:
     $$\text{Expected End} = \text{Shift End}$$
   - If $Last\_OUT < (\text{Expected End} - \text{Early Exit Grace})$, early exit is recorded.
5. **24-Hour Shifts:** Shifts with 24-hour rotations ($\text{End Time} \le \text{Start Time}$) are automatically excluded from late arrival/early exit flags.

---

### 6.4 Historical Attendance Processing & UI Controls

To reprocess past attendance:
- **API Methods:**
  - `artem_hrms.tasks.get_sync_status`: Returns earliest check-in date and last synced date.
  - `artem_hrms.tasks.trigger_historical_attendance_sync(start_date, end_date)`: Enqueues chunked sequential daily processing on the `long` background queue.
  - `artem_hrms.tasks.stop_attendance_sync`: Sets a global stop flag to gracefully abort the background job after the current day finishes.
- **UI Form Integration (`public/js/hr_settings.js`):**
  Adds buttons under `Actions` in **HR Settings**:
  - *"Sync Custom Attendance"*: Opens date picker dialog and triggers historical processing.
  - *"Stop Custom Attendance Sync"*: Sends graceful stop signal.

---

## 7. SSO, Authentication & Master Sync APIs

### 7.1 HMIS Employee Master Synchronization
- **Route:** `/api/method/artem_hrms.api.sync_employee_master.sync_employee_master`
- **Method:** `POST`
- **Access:** Whitelisted (`allow_guest=True`), executes under Administrator context.
- **Purpose:** Bulk-syncs master data from the central BMC HMIS portal.

#### Supported Update Fields
- `department` $\rightarrow$ Case-insensitive match against `tabDepartment`.
- `designation` $\rightarrow$ Case-insensitive match against `tabDesignation`.
- `branch` $\rightarrow$ Case-insensitive match against `tabBranch`.
- `employment_type` $\rightarrow$ Normalizes aliases (`"permanent"`, `"contractual"`) to canonical types.

#### Username Normalization
```python
def generate_normalized_username(user_id_input):
    username = str(user_id_input or "").replace("@bmcinternal.com", "")
    username = (username + "bmcinternal.com") if "@" in username else (username + "@bmcinternal.com")
    return "-".join(username.split())
```

---

### 7.2 Passwordless Custom Authentication
- **Route:** `/api/method/artem_hrms.api.custom_auth.custom_login`
- **Purpose:** Passwordless login for internal BMC staff.
- **Workflow:**
  1. Normalizes username to `*-@bmcinternal.com`.
  2. Verifies user exists and is active.
  3. Generates a cryptographic hash key.
  4. Stores `one_time_login_key:<key>` in Redis cache with 60-second TTL.
  5. Returns one-time login link: `/api/method/frappe.www.login.login_via_key?key=<key>`.

---

### 7.3 Helpdesk SSO Redirection
- **Route:** `/api/method/artem_hrms.api.login.login_to_helpdesk`
- **Workflow:** Generates a temporary single-use token and redirects the browser session directly to `/helpdesk/home`.

---

### 7.4 Desk UI Security & Navbar Filter Override
- **File:** `artem_hrms/overrides.py`
- **Purpose:** Hardens the Frappe desk interface for healthcare employees.
- **Implementation:** Monkey-patches `navbar_settings.get_navbar_settings` and `frappe.client_cache.get_doc`:
  - For non-administrators (users without `Administrator` or `System Manager` roles), it filters the user dropdown menu to only show:
    - **`Desktop`**
    - **`Display`**
    - **`Reload`**
  - Hides settings, documentation links, user management, and configuration shortcuts.

---

### 7.5 Desk Workspace Auto-Navigation & Persistent Sidebar
- **Auto-Navigation (`artem_hrms/public/js/redirect_bmc_hrms.js`):** Directs users from generic routes (`/desk`, `/desk/`, `/desk/people`) directly to the unified **`/desk/bmc-hrms`** workspace using a `sessionStorage` guard (`bmc_hrms_redirected`).
- **Persistent Sidebar & Branding Lock (`artem_hrms/public/js/persistent_bmc_hrms_sidebar.js`):** Wraps `frappe.ui.Sidebar` (`setup`, `set_workspace_sidebar`, `resolve_sidebar`, `show_sidebar_for_module`) and `frappe.ui.SidebarHeader.make` so navigating across all BMC HRMS modules and child workspaces (`Employee Lifecycle`, `BMC Attendance` / Attendance Dashboard, `My Team`, Lifecycle DocTypes, HR DocTypes, Reports) keeps **`BMC HRMS`** fixed as the single parent sidebar and upper-left branding without remounting the sidebar DOM.

---

## 8. Custom Reports & Analytics Engine

The app provides specialized attendance and punctuality reports tailored for hospital administration:

### 8.1 Attendance Report
- **Path:** `artem_hrms/report/attendance_report/`
- **Layout:** One row per employee with dynamic day-by-day columns across a date range (up to 90 days).
- **Cell Status Codes:**
  - `P` = Present / Work From Home
  - `HD` = Half Day
  - `A` = Absent
  - Leave code abbreviation (e.g. `CL`, `ML`, `EL`, or `L`)
- **Summary Columns:** Total Present, Total Absent, Total Leave, Remarks.
- **Filters:** Mandatory Date Range, multi-select Ward, multi-select Branch, cascading Department.

---

### 8.2 Attendance Source Report
- **Path:** `artem_hrms/report/attendance_source_report/`
- **Purpose:** Cross-audits punch capture sources to identify manual or web overrides vs biometric machine punches.
- **Columns:**
  - Ward Name, Organization (Branch), Employee ID, Employee Name, Department Name
  - Attendance Date, HOD Name
  - **Check-In Source** (`Biometric`, `Web`, `Mobile App`)
  - **Check-Out Source** (`Biometric`, `Web`, `Mobile App`)
  - Attendance Status, Shift Time, In Time, Out Time, Working Hours
  - Late Punch, Early Out, Missed Punch

---

### 8.3 Effective Attendance Report (Contractual Staff)
- **Path:** `artem_hrms/report/effective_attendance_report/`
- **Scope:** Filtered exclusively to `employment_type == "Contract"`.
- **Dual-Row Layout:** Each employee occupies **two contiguous rows**:
  1. **Row 1 ("P/A"):** Status abbreviation (`P`, `A`, `HD`, `L`) for each day.
  2. **Row 2 ("Working Hours"):** Exact hours worked each day (e.g., `8.25`, `4.00`), ending with cumulative total hours worked.
- **Permission Scoping:** Filters branches based on explicit `Branch` permissions or branches derived from permitted `Employee` records.

---

### 8.4 Monthly Attendance Report
- **Path:** `artem_hrms/report/monthly_attendance_report/`
- **Enhancements over Standard HRMS Report:**
  - Integrated `Sr. No.` as column 1 (consistent across UI table and Excel export).
  - Explicit links to `Ward` and `Branch` (Organization).
  - Grouping options: By Branch, Grade, Department, Designation.
  - Summarized view toggle.

---

### 8.5 Real-Time Attendance Dashboard (Server Script API)
- **Fixture Name:** `get-attendance-dashboard-data` (`fixtures/server_script.json`)
- **Front-End Consumer:** Custom HTML Block `Attendance_Dashboard`.
- **Capabilities:**
  - **Cascading Dropdowns:** Ward $\rightarrow$ Care Provider Type $\rightarrow$ Branch $\rightarrow$ Department $\rightarrow$ Designation $\rightarrow$ Shift.
  - **Real-Time KPI Cards:** Total Staff, Present, Absent, Half Day, On Leave, Late Arrivals, Early Outs, Missed Punches.
  - **Source Breakdown:** Biometric IN/OUT counts vs Web IN/OUT counts.
  - **Chart Matrices:** Department $\times$ Status stacked charts, Branch $\times$ Status stacked charts, and Department $\times$ Shift staffing allocation matrices.

---

## 9. Database Patches, Workspaces & System Fixtures

### Database Migration Patches (`patches.txt`)
Executed in sequence during `bench migrate`:
1. `setup_bmc_hrms_workspace` (v1 through v4): Configures the primary BMC HRMS Desk workspace with custom cards, shortcut links, and KPI metrics.
2. `setup_employee_lifecycle_workspace`: Sets up HR onboarding, transfers, promotions, and offboarding shortcuts.
3. `setup_hr_dashboard_workspace` & `drop_hr_dashboard_workspace`: Refines the dashboard view structure.
4. `create_my_team_workspace`: Manager self-service workspace for team attendance and leave tracking.
5. `propagate_bmc_hrms_sidebar`: Synchronizes the sidebar configuration for all desk users.
6. `vendor_integration.install`: Idempotently creates custom fields for `Branch` and `Employee`.
7. `property_setter_attendance_request`: Enforces mandatory explanations on attendance regularizations.

### Workspaces & Branding Fixtures
- **Workspaces:**
  - `BMC HRMS` (`hr/workspace/bmc_hrms/bmc_hrms.json`)
  - `BMC Attendance` (`artem_hrms/workspace/bmc_attendance/bmc_attendance.json`)
  - `Attendance Reports` (`artem_hrms/workspace/attendance_reports/attendance.json`)
  - `Employee Lifecycle` (`artem_hrms/workspace/employee_lifecycle/employee_lifecycle.json`)
- **Branding Assets:**
  - Custom BMC Municipal logo (`public/images/bmc_logo.png`, `bmc_hr_logo.svg`).
  - Custom Login Portal (`www/login.html`, `www/login.py`, `public/css/login.css`).

---

## Verification & Key File Quick Reference

| Component / Subsystem | Primary Code Location |
| :--- | :--- |
| **Ingest Endpoint & Matching Engine** | [biometric.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/api/biometric.py) |
| **Vendor Sync & Delta Engine** | [employee_sync.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/vendor_integration/employee_sync.py) |
| **Vendor HTTP Client & Dual Auth** | [api.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/vendor_integration/api.py) |
| **Daily Attendance & Late/Early Calc** | [tasks.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/tasks.py) |
| **Web Check-in Restriction & Parity** | [employee_checkin.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/doc_events/employee_checkin.py) |
| **UI Device ID Freeze Script** | [employee.js](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/public/js/employee.js) |
| **UI Web Check-in Interceptor** | [employee_checkin.js](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/public/js/employee_checkin.js) |
| **UI Historical Attendance Buttons** | [hr_settings.js](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/public/js/hr_settings.js) |
| **HMIS Master Sync Endpoint** | [sync_employee_master.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/api/sync_employee_master.py) |
| **Navbar Security Override** | [overrides.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/overrides.py) |
| **Application Event Hooks** | [hooks.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/hooks.py) |
| **Attendance Report** | [attendance_report.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/artem_hrms/report/attendance_report/attendance_report.py) |
| **Attendance Source Report** | [attendance_source_report.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/artem_hrms/report/attendance_source_report/attendance_source_report.py) |
| **Effective Attendance Report** | [effective_attendance_report.py](file:///c:/Users/Artem/Desktop/bmc-hrms/development/frappe-bench/apps/artem_hrms/artem_hrms/artem_hrms/report/effective_attendance_report/effective_attendance_report.py) |
