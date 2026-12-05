"""Đầu phiếu theo chi nhánh cho chứng từ mua / kho / thanh toán (mypos 0.5.0, docs/rules/roles.md §10).

Vì sao: Frappe 16.61 lọc DANH SÁCH và report (vd. Purchase Order Analysis, `build_match_conditions`) theo User Permission CHỈ trên ô
đầu phiếu, mỗi ô "trống hoặc thuộc danh sách" (Apply Strict User Permissions = 0). Phiếu để trống Kho / Cost Center ở đầu phiếu sẽ hiện
cho Manager mọi chi nhánh. Ngoài ra ERPNext điền Cost Center mặc định của công ty (vd. "Main - LC") vào từng dòng hàng, nên User
Permission Cost Center chặn khi Submit (đã chạy thật 2026-12-05: "linked to Cost Center 'Main - LC' in row 1").

Hook `validate` (doc_events, chạy SAU validate của ERPNext) cho Purchase Order / Purchase Receipt / Purchase Invoice / Payment Entry /
Stock Entry. Chỉ áp cho user bị User Permission Warehouse / Cost Center giới hạn trên DocType đó (System Manager / Administrator và
user không có User Permission: bỏ qua):
- Tự điền ô đầu phiếu đang trống (Cost Center: trống hoặc = mặc định công ty ngoài quyền): user chỉ có MỘT giá trị được phép -> giá trị
  đó; không thì mọi dòng cùng một giá trị -> giá trị đó.
- Dòng có Cost Center trống hoặc = mặc định công ty ngoài quyền -> lấy Cost Center đầu phiếu. Không đổi giá trị người dùng đã chọn khác.
- Vẫn trống -> frappe.throw. Chọn kho / Cost Center chi nhánh khác: User Permission của Frappe chặn (không xử lý ở đây).
"""

import frappe
from frappe import _
from frappe.core.doctype.user_permission.user_permission import get_user_permissions
from frappe.permissions import get_allowed_docs_for_doctype

ADMIN_ROLES = ("System Manager", "Administrator")

# doctype -> cấu hình: wh = [(ô đầu phiếu, bảng con, ô dòng)], wh_any = Stock Entry (chỉ cần một trong các ô kho),
# cc_rows = [(bảng con, ô dòng)] nhận Cost Center đầu phiếu.
CONFIG = {
	"Purchase Order": {"wh": [("set_warehouse", "items", "warehouse")], "cc_rows": [("items", "cost_center"), ("taxes", "cost_center")]},
	"Purchase Receipt": {"wh": [("set_warehouse", "items", "warehouse")], "cc_rows": [("items", "cost_center"), ("taxes", "cost_center")]},
	"Purchase Invoice": {"wh": [("set_warehouse", "items", "warehouse")], "cc_rows": [("items", "cost_center"), ("taxes", "cost_center")]},
	"Payment Entry": {"wh": [], "cc_rows": [("deductions", "cost_center"), ("taxes", "cost_center")]},
	"Stock Entry": {
		"wh": [("from_warehouse", "items", "s_warehouse"), ("to_warehouse", "items", "t_warehouse")],
		"wh_any": True,
		"cc_rows": [("items", "cost_center"), ("additional_costs", "cost_center")],
	},
}

LABEL = {
	"set_warehouse": "Set Target Warehouse / Accepted Warehouse",
	"from_warehouse": "Default Source Warehouse",
	"to_warehouse": "Default Target Warehouse",
}


def _is_admin(user):
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & set(ADMIN_ROLES))


def allowed_values(allow, doctype, user=None):
	"""Giá trị `allow` (Warehouse / Cost Center ...) user được phép trên `doctype`; [] = không bị giới hạn."""
	ups = get_user_permissions(user or frappe.session.user) or {}
	return list(dict.fromkeys(get_allowed_docs_for_doctype(ups.get(allow, []), doctype)))


def _uniform(doc, table, field, skip=()):
	values = {r.get(field) for r in doc.get(table) or [] if r.get(field) and r.get(field) not in skip}
	return values.pop() if len(values) == 1 else None


def _fill_warehouse(doc, cfg, allowed):
	for header, table, field in cfg["wh"]:
		if doc.get(header):
			continue
		value = _uniform(doc, table, field)
		if not value and len(allowed) == 1 and not cfg.get("wh_any"):
			value = allowed[0]
			for r in doc.get(table) or []:
				if not r.get(field):
					r.set(field, value)
		if value:
			doc.set(header, value)
	headers = [h for h, _t, _f in cfg["wh"]]
	if cfg.get("wh_any"):
		if not any(doc.get(h) for h in headers):
			frappe.throw(_("Chọn kho ở đầu phiếu ({0}) — kho của chi nhánh bạn. Phiếu không có kho ở đầu phiếu sẽ hiện cho mọi chi nhánh.")
				.format(" / ".join(_(LABEL[h]) for h in headers)), title=_("Thiếu kho đầu phiếu"))
	else:
		for h in headers:
			if not doc.get(h):
				frappe.throw(_("Chọn {0} ở đầu phiếu (kho của chi nhánh bạn). Các dòng đang dùng nhiều kho khác nhau hoặc chưa có kho.")
					.format(_(LABEL[h])), title=_("Thiếu kho đầu phiếu"))


def _fill_cost_center(doc, cfg, allowed):
	default_cc = frappe.get_cached_value("Company", doc.company, "cost_center") if doc.get("company") else None
	# Mặc định công ty chỉ bị coi là "chưa chọn" khi nằm ngoài quyền của user.
	stale = {None, ""} | ({default_cc} if default_cc and default_cc not in allowed else set())
	if doc.get("cost_center") in stale:
		value = allowed[0] if len(allowed) == 1 else None
		if not value:
			for table, field in cfg["cc_rows"]:
				value = _uniform(doc, table, field, skip=stale)
				if value:
					break
		doc.cost_center = value
	if not doc.get("cost_center"):
		frappe.throw(_("Chọn Cost Center ở đầu phiếu (Cost Center của chi nhánh bạn)."), title=_("Thiếu Cost Center"))
	for table, field in cfg["cc_rows"]:
		for r in doc.get(table) or []:
			if r.get(field) in stale:
				r.set(field, doc.cost_center)


def validate(doc, method=None):
	cfg = CONFIG.get(doc.doctype)
	user = frappe.session.user
	if not cfg or _is_admin(user):
		return
	wh_allowed = allowed_values("Warehouse", doc.doctype, user) if cfg["wh"] else []
	cc_allowed = allowed_values("Cost Center", doc.doctype, user)
	if wh_allowed:
		_fill_warehouse(doc, cfg, wh_allowed)
	if cc_allowed:
		_fill_cost_center(doc, cfg, cc_allowed)
