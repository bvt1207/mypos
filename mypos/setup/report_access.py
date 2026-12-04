"""Quyền mở report chuẩn của ERPNext trong card "Reports" (mypos 0.4.0, docs/rules/reports.md).

Frappe 16.61 (`frappe.desk.query_report.get_report_doc`): mở được report khi (1) `Report.is_permitted()` — user có một role trong
bảng roles của Report, NHƯNG nếu có bản ghi **Custom Role** cho report thì danh sách của Custom Role THAY THẾ bảng gốc
(`core/doctype/custom_role/custom_role.py::get_custom_allowed_roles`); và (2) quyền "report" trên `ref_doctype` (cấp ở PERMS,
`mypos/setup/roles.py`). Danh sách report của workspace / sidebar (`DeskViews.get_allowed_reports`) cũng đọc Custom Role.

Vì sao Custom Role, không sửa Report: bản ghi Report chuẩn được ERPNext nạp lại từ file khi migrate / cập nhật -> sửa bảng roles
sẽ bị ghi đè. Custom Role là bản ghi riêng của site, Frappe không ghi đè.

Quy tắc (idempotent, CHỈ THÊM, không xóa role nào):
- Report chưa có Custom Role -> tạo Custom Role = roles gốc của Report ∪ REPORT_ROLES[report] (giữ quyền của role ERPNext khác).
- Đã có Custom Role (do mypos hoặc admin tạo) -> chỉ thêm role còn thiếu trong REPORT_ROLES[report].
- Report không tồn tại / bị tắt -> bỏ qua, in cảnh báo.
Gọi từ after_install (lỗi ném ra) và after_migrate (lỗi ghi Error Log).
"""

import frappe

from mypos.setup.roles import ADMIN, MANAGER

# report -> role mypos cần thêm. Manager chỉ 3 report có lọc / mặc định theo chi nhánh (quyết định 2026-12-04):
# POS Register (User Permission POS Profile), Stock Ledger (User Permission Warehouse áp cho Stock Ledger Entry),
# Stock Projected Qty (KHÔNG lọc chi nhánh — cảnh báo trong docs). General Ledger / Gross Profit: chỉ Admin (không lọc chi nhánh).
REPORT_ROLES = {
	"POS Register": (MANAGER, ADMIN),
	"Stock Ledger": (MANAGER, ADMIN),
	"Stock Projected Qty": (MANAGER, ADMIN),
	"General Ledger": (ADMIN,),
	"Gross Profit": (ADMIN,),
}


def _report_roles(report):
	return [r.role for r in frappe.get_all("Has Role", filters={"parent": report, "parenttype": "Report"},
		fields=["role"], order_by="idx asc")]


def _ensure_report(report, wanted):
	"""Trả True nếu có ghi DB."""
	if not frappe.db.exists("Report", report):
		print(f"[mypos_reports] Bỏ qua {report}: Report không tồn tại")
		return False
	ref_doctype = frappe.db.get_value("Report", report, "ref_doctype")
	name = frappe.db.get_value("Custom Role", {"report": report}, "name")
	if not name:
		roles = list(dict.fromkeys(_report_roles(report) + list(wanted)))
		frappe.get_doc({"doctype": "Custom Role", "report": report, "ref_doctype": ref_doctype,
			"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
		print(f"[mypos_reports] Tạo Custom Role cho {report}: {roles}")
		return True
	doc = frappe.get_doc("Custom Role", name)
	have = {r.role for r in doc.roles}
	missing = [r for r in wanted if r not in have]
	if not missing:
		return False
	for r in missing:
		doc.append("roles", {"role": r})
	doc.save(ignore_permissions=True)
	print(f"[mypos_reports] Thêm role vào Custom Role {report}: {missing}")
	return True


def setup_report_access(raise_errors=False):
	changed = 0
	for report, wanted in REPORT_ROLES.items():
		try:
			if _ensure_report(report, wanted):
				frappe.db.commit()
				changed += 1
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"MYPOS: cấp quyền report {report} thất bại")
			print(f"[mypos_reports] LỖI: {report} — xem Error Log")
			if raise_errors:
				raise
	if changed:
		frappe.clear_cache()
	return changed
