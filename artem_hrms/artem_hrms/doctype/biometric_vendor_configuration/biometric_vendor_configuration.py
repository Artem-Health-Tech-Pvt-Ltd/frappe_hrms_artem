# Copyright (c) 2026, Artem and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.password import get_decrypted_password

from artem_hrms.vendor_integration.api import (
	PASSWORD_FIELDS,
	VendorConfigurationError,
	is_secret_field_active,
	resolve_vendor_auth,
)


class BiometricVendorConfiguration(Document):
	def preserve_existing_secrets(self):
		"""Prevent unrelated saves or partial updates from wiping out stored __Auth secrets."""
		if self.is_new() or not self.name:
			return

		old = self.get_doc_before_save() if hasattr(self, "get_doc_before_save") else None
		ignored = self.flags.ignore_save_passwords
		if ignored is True:
			return

		ignored_list = list(ignored) if isinstance(ignored, (list, tuple, set)) else []

		for fieldname in PASSWORD_FIELDS:
			if self.get(fieldname):
				continue

			# Allow explicit clearing only when the field is active for the current auth mode
			# and previously held a visible masked value that the user deleted.
			if old and old.get(fieldname) and is_secret_field_active(self, fieldname):
				continue

			existing_secret = get_decrypted_password(
				self.doctype, self.name, fieldname, raise_exception=False
			)
			if existing_secret:
				if fieldname not in ignored_list:
					ignored_list.append(fieldname)
				self.set(fieldname, "*" * len(existing_secret))

		if ignored_list:
			self.flags.ignore_save_passwords = ignored_list

	def before_save(self):
		self.preserve_existing_secrets()

	def validate_auth_configurations(self):
		"""Validate required credentials for configured Creation and Update auth modes."""
		if not (self.api_base_url or "").strip():
			frappe.throw(
				_(
					"API Base URL is required on Biometric Vendor Configuration '{0}'."
				).format(self.name or self.vendor_name or "<New>")
			)

		try:
			resolve_vendor_auth(self, section="create", validate_required=True)
			if (getattr(self, "update_auth_type", None) or "").strip():
				resolve_vendor_auth(self, section="update", validate_required=True)
		except VendorConfigurationError as err:
			frappe.throw(_(str(err)), title=_("Invalid Authentication Configuration"))

	def validate(self):
		self.preserve_existing_secrets()
		self.validate_auth_configurations()

		if not self.payload_mappings:
			frappe.throw(_("At least one Payload Mapping row is required."))

		# Validate Custom Headers JSON
		if self.custom_headers:
			try:
				parsed = json.loads(self.custom_headers)
				if not isinstance(parsed, dict):
					frappe.throw(_("Creation Custom Headers must be a valid JSON object."))
			except Exception as e:
				frappe.throw(_("Invalid JSON in Creation Custom Headers: {0}").format(e))

		if getattr(self, "update_custom_headers", None):
			try:
				parsed = json.loads(self.update_custom_headers)
				if not isinstance(parsed, dict):
					frappe.throw(_("Update Custom Headers must be a valid JSON object."))
			except Exception as e:
				frappe.throw(_("Invalid JSON in Update Custom Headers: {0}").format(e))

		# Ensure unique vendor_key within the child table.
		seen = set()
		for row in self.payload_mappings:
			if row.vendor_key in seen:
				frappe.throw(_("Duplicate vendor_key '{0}' in Payload Mappings.").format(row.vendor_key))
			seen.add(row.vendor_key)

		# Validate frappe_field exists on Employee DocType.
		employee_meta = frappe.get_meta("Employee")
		valid_fields = {df.fieldname for df in employee_meta.fields}
		for row in self.payload_mappings:
			if row.frappe_field not in valid_fields:
				frappe.throw(
					_("Row {0}: frappe_field '{1}' is not a valid field on Employee.").format(
						row.idx, row.frappe_field
					)
				)
