"""Quyền mở report chuẩn của ERPNext trong card "Reports" (mypos 0.4.0, docs/rules/reports.md).

Frappe 16.61 (`frappe.desk.query_report.get_report_doc`): mở được report khi (1) `Report.is_permitted()` — user có một role trong
bảng roles của Report, NHƯNG nếu có bản ghi **Custom Role** cho report thì danh sách của Custom Role THAY THẾ bảng gốc
(`core/doctype/custom_role/custom_role.py::get_custom_allowed_roles`); và (2) quyền "report" trên `ref_doctype` (cấp ở PERMS,
`mypos/setup/roles.py`). Danh sách report của workspace / sidebar (`DeskViews.get_allowed_reports`) cũng đọc Custom Role.

Vì sao Custom Role, không sửa Report: bản ghi Report chuẩn được ERPNext nạp lại từ file khi migrate / cập nhật -> sửa bảng roles
sẽ bị ghi đè. Custom Role là bản ghi riêng của site, Frappe không ghi đè.

Quy tắc (idempotent; chỉ thêm, trừ danh sách gỡ REPORT_ROLES_REMOVE do chính mypos từng thêm):
- Report chưa có Custom Role -> tạo Custom Role = roles gốc của Report ∪ REPORT_ROLES[report] (giữ quyền của role ERPNext khác).
- Đã có Custom Role (do mypos hoặc admin tạo) -> chỉ thêm role còn thiếu trong REPORT_ROLES[report].
- Role trong REPORT_ROLES_REMOVE[report] có trong Custom Role -> gỡ (chỉ các role đó).
- Report không tồn tại / bị tắt -> bỏ qua, in cảnh báo.
Gọi từ after_install (lỗi ném ra) và after_migrate (lỗi ghi Error Log).
"""

import frappe

from mypos.setup.roles import ADMIN, MANAGER

# report -> role mypos cần có (quyết định 2026-12-04, bản 0.4.0). Manager mở 4 report chuẩn có lọc theo chi nhánh bằng
# User Permission (đã chạy thật, docs/rules/reports.md): POS Register (POS Profile), Stock Ledger (Warehouse -> Stock Ledger Entry),
# General Ledger (Account + Cost Center -> GL Entry), Gross Profit (POS Profile + Cost Center -> Sales Invoice).
# Stock Projected Qty chuẩn KHÔNG lọc chi nhánh -> chỉ Admin; Manager dùng report bọc "Branch Stock Projected Qty" (hiển thị "Stock Projected Qty", roles trong file JSON).
REPORT_ROLES = {
	"POS Register": (MANAGER, ADMIN),
	"Stock Ledger": (MANAGER, ADMIN),
	"General Ledger": (MANAGER, ADMIN),
	"Gross Profit": (MANAGER, ADMIN),
	"Stock Projected Qty": (ADMIN,),
	# 0.5.0: lọc chi nhánh bằng build_match_conditions("Purchase Order") (User Permission Warehouse / Cost Center trên đầu phiếu, hook
	# purchase_hooks/branch_header.py bắt buộc điền) — đã chạy thật 2026-12-05 (Manager NH chỉ thấy PO của NH).
	"Purchase Order Analysis": (MANAGER, ADMIN),
}
# report -> role mypos từng thêm nay phải GỠ khỏi Custom Role (chỉ gỡ đúng các role này, không đụng role khác).
REPORT_ROLES_REMOVE = {
	"Stock Projected Qty": (MANAGER,),  # 0.4.0 bản đầu cấp cho Manager; report không lọc chi nhánh
}


def _report_roles(report):
	return [r.role for r in frappe.get_all("Has Role", filters={"parent": report, "parenttype": "Report"},
		fields=["role"], order_by="idx asc")]


def _ensure_report(report, wanted, remove=()):
	"""Trả True nếu có ghi DB."""
	if not frappe.db.exists("Report", report):
		print(f"[mypos_reports] Bỏ qua {report}: Report không tồn tại")
		return False
	ref_doctype = frappe.db.get_value("Report", report, "ref_doctype")
	name = frappe.db.get_value("Custom Role", {"report": report}, "name")
	if not name:
		roles = [r for r in dict.fromkeys(_report_roles(report) + list(wanted)) if r not in remove]
		frappe.get_doc({"doctype": "Custom Role", "report": report, "ref_doctype": ref_doctype,
			"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)
		print(f"[mypos_reports] Tạo Custom Role cho {report}: {roles}")
		return True
	doc = frappe.get_doc("Custom Role", name)
	have = {r.role for r in doc.roles}
	missing = [r for r in wanted if r not in have]
	drop = [r for r in remove if r in have]
	if not missing and not drop:
		return False
	for r in missing:
		doc.append("roles", {"role": r})
	if drop:
		doc.set("roles", [d for d in doc.roles if d.role not in drop])
	doc.save(ignore_permissions=True)
	print(f"[mypos_reports] Custom Role {report}: thêm {missing}, gỡ {drop}")
	return True


def setup_report_access(raise_errors=False):
	changed = 0
	for report, wanted in REPORT_ROLES.items():
		try:
			if _ensure_report(report, wanted, REPORT_ROLES_REMOVE.get(report, ())):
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
