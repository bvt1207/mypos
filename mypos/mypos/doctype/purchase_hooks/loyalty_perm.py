"""Loyalty Point Entry theo chi nhánh cho POS MANAGER (mypos 0.5.0, docs/rules/reports.md §7).

Loyalty Point Entry chỉ có customer / company (khách dùng chung toàn công ty), không có ô chi nhánh -> User Permission không lọc được.
Hook `permission_query_conditions` (danh sách, report view, get_list) + `has_permission` (mở / đọc từng dòng):
- Chỉ áp cho user có role POS MANAGER và KHÔNG phải System Manager / Administrator. User khác: hành vi chuẩn của ERPNext.
- Thấy dòng có hóa đơn (invoice_type = POS Invoice / Sales Invoice) thuộc POS Profile user đọc được theo User Permission
  (`frappe.get_list("POS Profile")`, cùng cách POS Shift Report xác định chi nhánh).
- Dòng không có hóa đơn (nhập tay, hết hạn...) hoặc hóa đơn không có POS Profile -> chỉ Admin thấy.
"""

import frappe

MANAGER = "POS MANAGER"
ADMIN_ROLES = ("System Manager", "Administrator")
INVOICE_TYPES = ("POS Invoice", "Sales Invoice")


def _restricted(user):
	if not user or user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	return MANAGER in roles and not (roles & set(ADMIN_ROLES))


def allowed_profiles(user):
	return frappe.get_list("POS Profile", pluck="name", limit_page_length=0, user=user)


def get_permission_query_conditions(user=None):
	user = user or frappe.session.user
	if not _restricted(user):
		return ""
	profiles = allowed_profiles(user)
	if not profiles:
		return "1=0"
	values = ", ".join(frappe.db.escape(p) for p in profiles)
	parts = []
	for invoice_type in INVOICE_TYPES:
		table = f"`tab{invoice_type}`"
		parts.append(
			f"(`tabLoyalty Point Entry`.invoice_type = {frappe.db.escape(invoice_type)} and `tabLoyalty Point Entry`.invoice in "
			f"(select inv.name from {table} inv where inv.pos_profile in ({values})))"
		)
	return "(" + " or ".join(parts) + ")"


def has_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if not _restricted(user):
		return True  # Frappe 16.61 has_controller_permissions: giá trị falsy (kể cả None) = TỪ CHỐI; hook chỉ được từ chối.
	if doc.get("invoice_type") not in INVOICE_TYPES or not doc.get("invoice"):
		return False
	profile = frappe.db.get_value(doc.invoice_type, doc.invoice, "pos_profile")
	return bool(profile) and profile in allowed_profiles(user)
