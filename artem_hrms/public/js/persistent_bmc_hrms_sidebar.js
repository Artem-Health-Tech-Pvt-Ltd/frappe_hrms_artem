// Keep the BMC HRMS sidebar and upper-left branding persistent across all
// BMC HRMS pages and child workspaces (e.g. Employee Lifecycle, Attendance
// Dashboard / BMC Attendance, My Team, Reports, and HR DocTypes).
//
// In Frappe Desk, navigating to a child Workspace that has its own
// Workspace Sidebar record causes Sidebar.set_workspace_sidebar() to call
// Sidebar.setup(child_title), which replaces the upper-left header label/icon
// and remounts the sidebar DOM. Intercepting sidebar resolution and setup
// keeps "BMC HRMS" as the single parent layout shell while allowing normal
// Frappe routing to swap only the main content area.

(function () {
	const BMC_SIDEBAR_TITLE = "BMC HRMS";
	const BMC_SIDEBAR_KEY = "bmc hrms";

	const BMC_WORKSPACE_KEYS = new Set([
		"bmc hrms",
		"bmc hr",
		"employee lifecycle",
		"bmc attendance",
		"attendance dashboard",
		"my team",
		"employee dashboard",
		"attendance reports",
		"hr dashboard",
		"hr",
		"hr setup",
		"leaves",
		"recruitment",
		"tenure",
		"expenses",
		"payroll",
		"shift & attendance",
		"tax & benefits",
		"performance",
	]);

	const BMC_MODULES = new Set([
		"artem hrms",
		"hr",
		"payroll",
		"setup",
	]);

	function has_bmc_sidebar() {
		return Boolean(frappe.boot?.workspace_sidebar_item?.[BMC_SIDEBAR_KEY]);
	}

	function get_bmc_link_targets() {
		const items = frappe.boot?.workspace_sidebar_item?.[BMC_SIDEBAR_KEY]?.items || [];
		const targets = new Set();
		items.forEach((item) => {
			if (item.link_to) {
				targets.add(String(item.link_to).toLowerCase());
			}
		});
		return targets;
	}

	function is_bmc_sidebar_name(name) {
		if (!name) return false;
		const key = String(name).trim().toLowerCase();
		if (BMC_WORKSPACE_KEYS.has(key)) return true;
		const cfg = frappe.boot?.workspace_sidebar_item?.[key];
		if (cfg && (cfg.app === "artem_hrms" || cfg.app === "hrms")) {
			return true;
		}
		return false;
	}

	function is_bmc_module(module_name) {
		if (!module_name) return false;
		const mod_key = String(module_name).trim().toLowerCase();
		if (BMC_MODULES.has(mod_key)) return true;
		const slug = mod_key.replace(/[ -]/g, "_");
		const app = frappe.boot?.module_app?.[slug] || frappe.boot?.module_app?.[mod_key];
		return app === "artem_hrms" || app === "hrms";
	}

	function is_external_workspace_route(route) {
		if (!route || !route.length) return false;
		const first = String(route[0] || "").toLowerCase();
		const second = String(route[1] || "").toLowerCase();

		// Explicit workspace route (e.g. /desk/erpnext-settings -> ["Workspaces", "ERPNext Settings"])
		if (first === "workspaces" && second && second !== "private") {
			if (!is_bmc_sidebar_name(route[1])) {
				const ws = (frappe.boot?.workspaces?.pages || []).find(
					(p) => String(p.name || "").toLowerCase() === second
				);
				if (ws && ws.app && ws.app !== "artem_hrms" && ws.app !== "hrms") {
					return true;
				}
				if (frappe.boot?.workspace_sidebar_item?.[second]) {
					return true;
				}
			}
		}

		// Two-segment direct sidebar route for another non-HR app
		if (route.length === 2 && second && frappe.boot?.workspace_sidebar_item?.[second]) {
			if (!is_bmc_sidebar_name(route[1])) {
				return true;
			}
		}
		return false;
	}

	function should_use_bmc_sidebar(sidebar, route, router, resolved_target) {
		if (!has_bmc_sidebar()) return false;

		if (resolved_target && is_bmc_sidebar_name(resolved_target)) {
			return true;
		}

		const route_list = route || (frappe.get_route ? frappe.get_route() : []);
		if (route_list.length >= 2 && is_bmc_sidebar_name(route_list[1])) {
			return true;
		}

		const entity =
			sidebar && typeof sidebar.entity_from_route === "function"
				? sidebar.entity_from_route(route_list)
				: route_list[1] || route_list[0];

		if (entity) {
			const entity_key = String(entity).toLowerCase();
			if (is_bmc_sidebar_name(entity) || get_bmc_link_targets().has(entity_key)) {
				return true;
			}
			const meta_module = locals?.DocType?.[entity]?.module;
			if (meta_module && is_bmc_module(meta_module)) {
				return true;
			}
		}

		if (router?.meta?.module && is_bmc_module(router.meta.module)) {
			return true;
		}

		// If BMC HRMS is already the active layout shell and the user is not
		// explicitly switching to a different app's workspace, stay on BMC HRMS.
		if (
			sidebar &&
			sidebar.sidebar_title === BMC_SIDEBAR_TITLE &&
			!is_external_workspace_route(route_list)
		) {
			return true;
		}

		return false;
	}

	function patch_sidebar() {
		if (!window.frappe || !frappe.ui || !frappe.ui.Sidebar) return false;
		if (frappe.ui.Sidebar.prototype.__bmc_hrms_persistent_patched) return true;

		const proto = frappe.ui.Sidebar.prototype;
		const orig_setup = proto.setup;
		const orig_set_workspace_sidebar = proto.set_workspace_sidebar;
		const orig_resolve_sidebar = proto.resolve_sidebar;
		const orig_show_sidebar_for_module = proto.show_sidebar_for_module;

		proto.setup = function (workspace_title) {
			let effective_title = workspace_title;
			if (has_bmc_sidebar() && is_bmc_sidebar_name(workspace_title)) {
				effective_title = BMC_SIDEBAR_TITLE;
			}

			// Reuse the already-mounted BMC HRMS sidebar & header without remounting
			if (
				effective_title === BMC_SIDEBAR_TITLE &&
				this.sidebar_title === BMC_SIDEBAR_TITLE &&
				!this.edit_mode &&
				this.wrapper &&
				this.wrapper.find(".sidebar-header").length > 0 &&
				Array.isArray(this.items) &&
				this.items.length > 0
			) {
				this.set_active_workspace_item();
				return;
			}

			return orig_setup.call(this, effective_title);
		};

		proto.set_workspace_sidebar = function (router) {
			if (!has_bmc_sidebar()) {
				return orig_set_workspace_sidebar.call(this, router);
			}

			try {
				const route = frappe.get_route();
				let target;

				if (route.length === 2 && frappe.boot.workspace_sidebar_item[route[1].toLowerCase()]) {
					target = route[1];
				} else {
					const entity = this.entity_from_route(route);
					const module = router?.meta?.module;
					target = this.resolve_sidebar(entity, module);
				}

				if (should_use_bmc_sidebar(this, route, router, target)) {
					target = BMC_SIDEBAR_TITLE;
				}

				if (target && target !== this.sidebar_title) {
					this.setup(target);
				}
			} catch (e) {
				console.error(e);
			}

			this.set_active_workspace_item();
		};

		proto.resolve_sidebar = function (entity, module) {
			if (
				has_bmc_sidebar() &&
				(is_bmc_sidebar_name(entity) ||
					(entity && get_bmc_link_targets().has(String(entity).toLowerCase())) ||
					is_bmc_module(module) ||
					this.sidebar_title === BMC_SIDEBAR_TITLE)
			) {
				const route = frappe.get_route ? frappe.get_route() : [];
				if (!is_external_workspace_route(route)) {
					this.preferred_sidebars = [BMC_SIDEBAR_TITLE];
					return BMC_SIDEBAR_TITLE;
				}
			}
			return orig_resolve_sidebar.call(this, entity, module);
		};

		proto.show_sidebar_for_module = function (module) {
			if (has_bmc_sidebar() && (is_bmc_module(module) || this.sidebar_title === BMC_SIDEBAR_TITLE)) {
				const route = frappe.get_route ? frappe.get_route() : [];
				if (!is_external_workspace_route(route)) {
					if (this.sidebar_title !== BMC_SIDEBAR_TITLE) {
						this.setup(BMC_SIDEBAR_TITLE);
					} else {
						this.set_active_workspace_item();
					}
					return;
				}
			}
			return orig_show_sidebar_for_module.call(this, module);
		};

		if (frappe.ui.SidebarHeader && !frappe.ui.SidebarHeader.prototype.__bmc_hrms_header_patched) {
			const hdr_proto = frappe.ui.SidebarHeader.prototype;
			const orig_make = hdr_proto.make;
			hdr_proto.make = function () {
				if (this.sidebar && is_bmc_sidebar_name(this.sidebar.sidebar_title)) {
					this.title = BMC_SIDEBAR_TITLE;
					this.sidebar.sidebar_title = BMC_SIDEBAR_TITLE;
					this.sidebar.workspace_title = BMC_SIDEBAR_KEY;
				}
				return orig_make.call(this);
			};
			hdr_proto.__bmc_hrms_header_patched = true;
		}

		// Also keep an already-instantiated sidebar synchronized
		if (frappe.app && frappe.app.sidebar && has_bmc_sidebar()) {
			const route = frappe.get_route ? frappe.get_route() : [];
			if (
				frappe.app.sidebar.sidebar_title !== BMC_SIDEBAR_TITLE &&
				should_use_bmc_sidebar(frappe.app.sidebar, route, null, frappe.app.sidebar.sidebar_title)
			) {
				frappe.app.sidebar.setup(BMC_SIDEBAR_TITLE);
			}
		}

		proto.__bmc_hrms_persistent_patched = true;
		return true;
	}

	if (!patch_sidebar()) {
		$(document).on("app_ready desk_ready", patch_sidebar);
	}
})();
