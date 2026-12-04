"""Branch Stock Projected Qty — report "Stock Projected Qty" chuẩn của ERPNext, dữ liệu giới hạn theo kho chi nhánh (mypos 0.4.0).

Hiển thị cho Manager với tiêu đề "Stock Projected Qty" (nhãn link workspace + tiêu đề trang đặt trong .js); tên Report nội bộ khác tên
chuẩn vì tên là khóa chính. Report chuẩn truy vấn thẳng Bin, không áp User Permission (đã chạy thật) -> report chuẩn chỉ cho Admin,
Manager dùng bản này (docs/rules/reports.md).

- Bộ lọc / cột / số liệu: của report chuẩn — `execute` gọi thẳng `erpnext...stock_projected_qty.execute`; bộ lọc .js chép nguyên văn
  (selfcheck so danh sách bộ lọc với file gốc).
- System Manager / Administrator: y hệt report chuẩn, không giới hạn.
- Người khác (POS MANAGER): kho được phép = User Permission Warehouse áp cho Bin (seed s26, roles.md §1).
  - Không có kho nào -> không trả dữ liệu (thông báo).
  - Chọn kho ngoài danh sách -> lỗi quyền.
  - Không chọn kho -> áp toàn bộ kho được phép (1 kho: điền vào bộ lọc; nhiều kho: chạy rồi giữ các dòng thuộc kho được phép).
  - Luôn lọc lại dòng kết quả theo kho được phép (phòng kho nhóm).
Giới hạn nằm trong `execute` nên áp cho mọi đường chạy: xem trên trang, Export, prepared report.
"""

import frappe
from frappe import _

NO_WAREHOUSE_MSG = _(
	"Tài khoản của bạn chưa được gán kho chi nhánh (User Permission Warehouse áp cho Bin). Vui lòng nhờ quản trị cấu hình."
)


def _is_admin():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


def allowed_warehouses():
	"""Kho được phép của user hiện tại; None = không giới hạn (System Manager)."""
	if _is_admin():
		return None
	from frappe.core.doctype.user_permission.user_permission import get_user_permissions
	from frappe.permissions import get_allowed_docs_for_doctype

	return sorted(set(get_allowed_docs_for_doctype(get_user_permissions().get("Warehouse", []), "Bin")))


@frappe.whitelist()
def get_allowed_warehouses():
	"""Cho bộ lọc Warehouse ở trình duyệt: {"restricted": bool, "warehouses": [...]}. Chỉ là gợi ý; server vẫn ép trong execute."""
	allowed = allowed_warehouses()
	return {"restricted": allowed is not None, "warehouses": allowed or []}


def execute(filters=None):
	from erpnext.stock.report.stock_projected_qty.stock_projected_qty import execute as standard_execute
	from erpnext.stock.report.stock_projected_qty.stock_projected_qty import get_columns

	filters = frappe._dict(filters or {})
	allowed = allowed_warehouses()
	if allowed is not None:
		if not allowed:
			return get_columns(), [], NO_WAREHOUSE_MSG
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
	return (columns, data, *result[2:])
