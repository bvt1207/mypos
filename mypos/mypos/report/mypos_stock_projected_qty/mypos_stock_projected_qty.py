"""MYPOS Stock Projected Qty — bọc mỏng report chuẩn ERPNext "Stock Projected Qty", giới hạn kho theo chi nhánh (mypos 0.4.0).

Report chuẩn truy vấn thẳng Bin, không áp User Permission (đã chạy thật: Manager thấy tồn mọi kho) -> Manager dùng report này,
report chuẩn chỉ cho Admin (docs/rules/reports.md).

- System Manager / Administrator: y hệt report chuẩn (không giới hạn).
- Người khác (POS MANAGER): kho được phép = User Permission Warehouse áp cho Bin (seed s26). Không có -> báo lỗi, không trả dữ liệu.
  Bộ lọc Warehouse phải là một kho được phép (chọn kho khác -> lỗi); để trống mà chỉ có 1 kho -> tự điền kho đó. Sau khi gọi
  report chuẩn, mọi dòng có kho ngoài danh sách bị bỏ (phòng khi bộ lọc là kho nhóm).
Cột / số liệu: giữ nguyên của report chuẩn (gọi chính hàm execute của ERPNext).
"""

import frappe
from frappe import _

NO_WAREHOUSE_MSG = _(
	"Tài khoản của bạn chưa được gán kho chi nhánh (User Permission Warehouse áp cho Bin). Vui lòng nhờ quản trị cấu hình."
)


def _is_admin():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


def allowed_warehouses():
	"""Danh sách kho được phép của user hiện tại (None = không giới hạn)."""
	if _is_admin():
		return None
	from frappe.core.doctype.user_permission.user_permission import get_user_permissions
	from frappe.permissions import get_allowed_docs_for_doctype

	return sorted(set(get_allowed_docs_for_doctype(get_user_permissions().get("Warehouse", []), "Bin")))


def execute(filters=None):
	from erpnext.stock.report.stock_projected_qty.stock_projected_qty import execute as standard_execute

	filters = frappe._dict(filters or {})
	allowed = allowed_warehouses()
	if allowed is not None:
		if not allowed:
			frappe.throw(NO_WAREHOUSE_MSG, frappe.PermissionError)
		if filters.get("warehouse"):
			if filters.warehouse not in allowed:
				frappe.throw(_("Bạn chỉ xem được tồn của kho: {0}").format(", ".join(allowed)), frappe.PermissionError)
		elif len(allowed) == 1:
			filters.warehouse = allowed[0]

	result = standard_execute(filters)
	columns, data = result[0], result[1]
	if allowed is not None:
		idx = next((i for i, c in enumerate(columns) if isinstance(c, dict) and c.get("fieldname") == "warehouse"), None)

		def wh(row):
			if isinstance(row, dict):
				return row.get("warehouse")
			return row[idx] if idx is not None and len(row) > idx else None

		data = [row for row in data if wh(row) in allowed]
	return columns, data
