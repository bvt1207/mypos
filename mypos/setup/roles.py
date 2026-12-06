"""Role POS + quyền DocType (Custom DocPerm, permlevel 0) của app MYPOS.

`PERMS` / `ROLES` dưới đây là NGUỒN CHUẨN quyền cho 3 role MYPOS (POS CASHIER / POS KITCHEN / POS MANAGER)
và quyền Read / Report tối thiểu của System Manager trên ref_doctype của các report trong card Reports (0.4.0).
Không dùng fixture Custom DocPerm (xem docs/rules/roles.md §3).

Gọi từ `mypos/setup/install.py`:
- after_install  -> site cài mới (lỗi được ném ra: cài thiếu quyền thì phải biết ngay).
- after_migrate  -> mỗi lần `bench migrate` (lỗi chỉ ghi Error Log + in cảnh báo, KHÔNG làm migrate thất bại).

Idempotent, CHỈ THÊM, không bao giờ xóa / tắt (ngoại lệ: PERMS_REVOKE, xem dưới):
- Role chưa có -> tạo với desk_access theo ROLES. Role đã có -> không đổi.
- DocType trong PERMS chưa có Custom DocPerm nào -> setup_custom_perms MỘT lần (chép DocPerm chuẩn, role ERPNext
  khác không mất quyền).
- Chưa có dòng (parent, role, permlevel 0) -> add_permission. Khóa này trùng khóa của update_permission_property
  (Frappe v16 không lọc if_owner ở hàm đó).
- Cờ quyền trong PERMS đang 0 -> bật 1. Cờ khác (admin tự thêm) giữ nguyên; ngoại lệ duy nhất: PERMS_REVOKE (cờ do lỗi cũ của file này bật).
- Dòng mới tạo với đúng quyền đầu tiên của PERMS (không mặc định Read).
- Dòng Custom DocPerm trùng (parent, role, permlevel) -> chỉ IN ra để xem tay, không xóa.
- Không đụng DocType ngoài PERMS, không đụng User Permission. Không có gì thiếu -> không ghi DB.
Không cấp delete. Không cấp cancel / amend, NGOẠI LỆ DUY NHẤT: POS MANAGER trên Purchase Order (quyết định Van 2026-12-05,
docs/rules/roles.md §2).
"""

import frappe

CASHIER = "POS CASHIER"
KITCHEN = "POS KITCHEN"
MANAGER = "POS MANAGER"
# Role chuẩn của Frappe (không tạo, không có trong ROLES): chỉ dùng làm khóa PERMS cho quyền xem report (0.4.0).
ADMIN = "System Manager"

# role -> desk_access (chỉ dùng khi TẠO MỚI role). KITCHEN = 1 từ 2026-11-17: vào /desk, bấm POS
# -> /pos/kitchen; quyền DocType vẫn tối thiểu (chỉ Read, xem PERMS).
ROLES = {
	CASHIER: 1,
	KITCHEN: 1,
	MANAGER: 1,
}

_SHIFT = ["select", "read", "write", "create", "submit"]
# CASHIER chỉ thấy / sửa ca và phiếu đóng ca do chính mình tạo (Only If Creator, 2026-11-20).
# Ca MANAGER mở thay thì Cashier không thấy trên Desk -> MANAGER đóng thay. Quy tắc mở/đóng: pos_shift_hooks.py.
_SHIFT_CASHIER = _SHIFT + ["if_owner"]
_INVOICE = ["select", "read", "write", "create", "submit"]
# MANAGER có thêm "report" trên POS Invoice (2026-11-21, ban đầu cho Script Report "MYPOS Review Queue" — đã bỏ 2026-11-23).
# Giữ cờ: hàm này không tắt cờ đã bật, và cờ vẫn cho MANAGER dùng Report view của POS Invoice. CASHIER không cần.
_INVOICE_MANAGER = _INVOICE + ["report"]
_MASTER_RW = ["select", "read", "write", "create"]
_LOOKUP = ["select", "read"]  # danh mục chỉ để chọn trong ô Link (0.4.0)
_STOCK_DOC = ["select", "read", "write", "create", "submit"]  # chứng từ kho, không Cancel / Delete (0.4.0)
# 0.5.0 mua hàng: chứng từ mua + thanh toán, không Cancel / Delete. Purchase Order là NGOẠI LỆ có Cancel + Amend (Van yêu cầu)
# và Report (bắt buộc để mở Purchase Order Analysis: Frappe kiểm quyền report trên ref_doctype).
_BUY_DOC = ["select", "read", "write", "create", "submit"]
_PURCHASE_ORDER = _BUY_DOC + ["cancel", "amend", "report"]

# role -> {doctype: [ptype, ...]}
PERMS = {
	CASHIER: {
		"POS Opening Entry": _SHIFT_CASHIER,
		"POS Closing Entry": _SHIFT_CASHIER,
		"POS Profile": ["select", "read"],
		"MYPOS Menu": ["read"],
		"MYPOS Buzzer": ["read"],
		"Account": ["read"],
		"Customer": ["read"],
		"Item": ["read"],
		"POS Invoice": _INVOICE,
		"POS Invoice Merge Log": _INVOICE,
		"Sales Invoice": _INVOICE,
		"Address": ["read"],
		"Contact": ["read"],
		"MYPOS Option Group": ["read"],
		"MYPOS Order QR": ["read"],
		"MYPOS Banner": ["read"],
	},
	KITCHEN: {
		"MYPOS Menu": ["read"],
		"MYPOS Buzzer": ["read"],
		"MYPOS Option Group": ["read"],
	},
	MANAGER: {
		# 0.4.0: + "report" cho POS Shift Report (ref_doctype POS Opening Entry).
		"POS Opening Entry": _SHIFT + ["report"],
		"POS Closing Entry": _SHIFT,
		"POS Profile": _MASTER_RW,
		"MYPOS Menu": _MASTER_RW,
		"MYPOS Buzzer": _MASTER_RW,
		"Account": _MASTER_RW,
		"Customer": _MASTER_RW,
		"POS Invoice": _INVOICE_MANAGER,
		"POS Invoice Merge Log": _INVOICE,
		# 0.4.0: + "report" cho report Gross Profit (ref_doctype Sales Invoice); dữ liệu lọc theo chi nhánh bằng User Permission
		# POS Profile + Cost Center trên Sales Invoice (docs/rules/reports.md).
		"Sales Invoice": _INVOICE + ["report"],
		"Address": ["read", "write", "create"],
		"Contact": ["read", "write", "create"],
		"Branch": _MASTER_RW,
		"MYPOS Option Group": ["read", "write", "create"],
		"MYPOS Order QR": _MASTER_RW,
		"MYPOS Banner": _MASTER_RW,
		# 0.4.0: thay role ERPNext Sales Manager (bỏ khỏi Manager, docs/rules/roles.md §1) để vẫn quản lý khuyến mãi.
		"Pricing Rule": _MASTER_RW,
		"Promotional Scheme": _MASTER_RW,
		# 0.4.0: card Reports (docs/rules/reports.md). Script report chỉ kiểm quyền Report trên ref_doctype:
		# Stock Ledger -> Stock Ledger Entry, General Ledger -> GL Entry, Branch Stock Projected Qty (bọc) -> Item,
		# POS Register -> POS Invoice (đã có "report"), Gross Profit -> Sales Invoice (ở trên).
		# Dữ liệu chi nhánh khác bị chặn bằng User Permission của từng Manager (Warehouse / Account / Cost Center), roles.md §1.
		"Stock Ledger Entry": ["read", "report"],
		"GL Entry": ["read", "report"],
		"Item": _MASTER_RW + ["report"],
		# 0.4.0 nhóm a (thay quyền của 4 role ERPNext đã bỏ): tra danh mục ở form POS Profile / Item / Customer.
		# Loyalty Program: CHỈ Select + Read (link ở workspace MYPOS Manager từ 2026-12-05) — KHÔNG Write / Create: chương trình áp toàn
		# công ty (bậc tích điểm, hệ số quy đổi), không giới hạn theo chi nhánh được; Admin / System Manager cấu hình. Form chỉ cần thêm
		# Customer Group / Territory / Company / Cost Center (cùng nhóm này) + Account (ở trên); Project (ô tùy chọn) không cấp.
		**{dt: _LOOKUP for dt in (
			"Company", "Currency", "Warehouse", "Price List", "Mode of Payment", "Cost Center", "Item Group", "UOM",
			"Brand", "Customer Group", "Territory", "Loyalty Program", "Item Tax Template",
		)},
		"POS Settings": ["read"],
		"Stock Settings": ["read"],
		# 0.4.0 nhóm b: định mức chỉ xem; nhập / kiểm kho chi nhánh (User Permission Warehouse áp cho 2 DocType này).
		"Product Bundle": ["read"],
		"Stock Entry": _STOCK_DOC,
		"Stock Reconciliation": _STOCK_DOC,
		"Bin": ["read"],
		# 0.4.0: chỉ Select (không Read) — ô Link User (Cashier của POS Shift Report); gợi ý do get_cashiers lọc theo chi nhánh.
		# Frappe 16.61 đã cho role "Desk User" Select trên User sẵn (dòng này ghi rõ ý định). Read sẽ mở chi tiết mọi user: email / SĐT / IP.
		"User": ["select"],
		# 0.5.0 mua hàng cho chi nhánh (docs/rules/roles.md §10). Đã chạy thật (2026-12-05, rollback): chuỗi PO -> PR -> PI -> Payment Entry
		# chạy được chỉ với các dòng dưới + lookup sẵn có của 0.4.0; không cần thêm Select / Read nào khác. Giới hạn chi nhánh: User Permission
		# Warehouse / Cost Center / Account (chỉ Payment Entry) / Mode of Payment + hook đầu phiếu (purchase_hooks/branch_header.py).
		"Purchase Order": _PURCHASE_ORDER,
		"Purchase Receipt": _BUY_DOC,
		"Purchase Invoice": _BUY_DOC,
		"Payment Entry": _BUY_DOC,
		"Stock Entry Type": _LOOKUP,
		"Supplier": ["read"],
		"Supplier Group": ["read"],
		"Buying Settings": ["read"],
		"Bank Account": ["read"],
		# Chỉ Read; lọc theo chi nhánh bằng hook permission_query_conditions / has_permission (loyalty_hooks/loyalty_perm.py).
		"Loyalty Point Entry": ["read"],
	},
	# 0.4.0: Admin = System Manager xem đủ 5 report của card Reports. DocPerm chuẩn của ERPNext 16.61 không cho System Manager
	# quyền Read / Report trên các ref_doctype này (đã kiểm trên site). Chỉ Read + Report, không ghi.
	ADMIN: {
		"POS Opening Entry": ["read", "report"],  # POS Shift Report
		"POS Invoice": ["read", "report"],
		"Sales Invoice": ["read", "report"],
		"Stock Ledger Entry": ["read", "report"],
		"GL Entry": ["read", "report"],
		"Item": ["read", "report"],
		# 0.5.0: card Purchasing + Purchase Order Analysis + Loyalty Point Entry. DocPerm chuẩn ERPNext 16.61 không cho System Manager
		# Read các DocType này (đã kiểm trên site 2026-12-05). Chỉ Read (+ Report cho PO Analysis), không ghi.
		"Purchase Order": ["read", "report"],
		"Purchase Receipt": ["read"],
		"Purchase Invoice": ["read"],
		"Payment Entry": ["read"],
		"Supplier": ["read"],
		"Loyalty Point Entry": ["read"],
	},
}


# Cờ phải TẮT (ngoại lệ của quy tắc "chỉ thêm"): chỉ những cờ do lỗi cũ của _ensure_doctype bật (add_permission mặc định "read").
# 0.4.0 bản đầu tạo dòng POS MANAGER / User với Select + Read; thiết kế là CHỈ Select (Read mở chi tiết mọi user — email / SĐT / IP).
PERMS_REVOKE = {
	MANAGER: {"User": ["read"]},
}

# Dòng Custom DocPerm phải XÓA (ngoại lệ thứ hai của quy tắc "chỉ thêm", 2026-12-06): role không thuộc MYPOS từng nằm trong DocPerm
# chuẩn của file JSON (MYPOS Menu: "Manager", "Sales User" — đã bỏ khỏi JSON). setup_custom_perms đã chép chúng sang Custom DocPerm trên
# site cũ, nên sửa JSON không đủ. Quyết định: chỉ dùng 3 role POS (+ System Manager), không role đính kèm. Code MYPOS không dựa vào 2 role
# này (/pos, /order, Pha chế đọc menu bằng get_all / get_doc phía server). Chỉ xóa đúng (DocType, role) liệt kê dưới đây.
PERMS_DROP_ROLES = {
	"MYPOS Menu": ["Manager", "Sales User"],
}


def _ensure_roles(stats):
	for role, desk_access in ROLES.items():
		if frappe.db.exists("Role", role):
			continue  # role từ fixture / tạo tay: không đổi desk_access
		frappe.get_doc(
			{"doctype": "Role", "role_name": role, "desk_access": desk_access, "disabled": 0}
		).insert(ignore_permissions=True)
		stats["roles"] += 1


def _perm_row(doctype, role):
	"""Dòng Custom DocPerm theo (parent, role, permlevel 0) — CÙNG khóa mà
	frappe.permissions.update_permission_property dùng để tìm dòng cần bật cờ (không lọc if_owner)."""
	return frappe.db.get_value(
		"Custom DocPerm",
		{"parent": doctype, "role": role, "permlevel": 0},
		"name",
		order_by="creation asc, name asc",
	)


def _managed_doctypes():
	doctypes = []
	for doctypes_of_role in PERMS.values():
		for dt in doctypes_of_role:
			if dt not in doctypes:
				doctypes.append(dt)
	return doctypes


def _report_duplicates(doctypes, stats):
	"""Dòng Custom DocPerm trùng (parent, role, permlevel): chỉ in ra, KHÔNG xóa (có thể do admin thêm tay)."""
	for doctype in doctypes:
		groups = frappe.db.sql(
			"""SELECT role, permlevel, COUNT(*) AS n FROM `tabCustom DocPerm` WHERE parent = %s
			GROUP BY role, permlevel HAVING COUNT(*) > 1""",
			doctype,
			as_dict=True,
		)
		for g in groups:
			print(f"[mypos_roles] CẢNH BÁO: {g.n} dòng Custom DocPerm trùng ({doctype} / {g.role} / permlevel {g.permlevel}) — xem tay")
			stats["duplicates"] += 1


def _ensure_doctype(doctype, stats):
	"""Bảo đảm quyền của mọi role MYPOS trên MỘT DocType. Trả True nếu có ghi DB."""
	from frappe.permissions import add_permission, setup_custom_perms, update_permission_property

	changed = False
	if setup_custom_perms(doctype):
		stats["setup"] += 1
		changed = True

	for role, doctypes_of_role in PERMS.items():
		ptypes = doctypes_of_role.get(doctype)
		if not ptypes:
			continue
		name = _perm_row(doctype, role)
		if not name:
			# Tạo dòng với ĐÚNG quyền đầu tiên của PERMS (trước 2026-12-05 luôn "read" -> dòng chỉ cần Select cũng bị bật Read).
			add_permission(doctype, role, 0, ptypes[0])
			name = _perm_row(doctype, role)
			stats["rows"] += 1
			changed = True
		current = frappe.db.get_value("Custom DocPerm", name, ptypes, as_dict=True) or {}
		for ptype in ptypes:
			if not current.get(ptype):
				update_permission_property(doctype, role, 0, ptype, 1)
				stats["flags"] += 1
				changed = True

	# Tắt đúng các cờ trong PERMS_REVOKE (chỉ cờ do lỗi cũ của chính hàm này bật); không đụng cờ nào khác.
	for role, doctypes_of_role in PERMS_REVOKE.items():
		ptypes = doctypes_of_role.get(doctype)
		name = _perm_row(doctype, role) if ptypes else None
		if not name:
			continue
		current = frappe.db.get_value("Custom DocPerm", name, ptypes, as_dict=True) or {}
		for ptype in ptypes:
			if current.get(ptype):
				update_permission_property(doctype, role, 0, ptype, 0)
				stats["flags"] += 1
				changed = True

	# Xóa dòng Custom DocPerm của role thừa (PERMS_DROP_ROLES); không có dòng -> không ghi DB.
	for role in PERMS_DROP_ROLES.get(doctype, []):
		names = frappe.get_all("Custom DocPerm", filters={"parent": doctype, "role": role}, pluck="name")
		for name in names:
			frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)
			stats["dropped"] += 1
			changed = True
		if names:
			print(f"[mypos_roles] Đã xóa {len(names)} dòng Custom DocPerm thừa: {doctype} / {role}")

	if changed:
		frappe.clear_cache(doctype=doctype)
	return changed


def _log(title, raise_errors):
	frappe.log_error(title=title)
	print(f"[mypos_roles] LỖI: {title} — xem Error Log")
	if raise_errors:
		raise


def setup_roles_and_permissions(raise_errors=False):
	"""Bảo đảm 3 role + quyền theo PERMS. Lỗi từng bước: ghi Error Log, đi tiếp (raise_errors=True thì ném lại)."""
	stats = {"roles": 0, "setup": 0, "rows": 0, "flags": 0, "dropped": 0, "skipped": 0, "duplicates": 0, "errors": 0}

	try:
		_ensure_roles(stats)
		if stats["roles"]:
			frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		stats["errors"] += 1
		_log("MYPOS: tạo Role POS thất bại", raise_errors)

	for doctype in _managed_doctypes():
		if not frappe.db.exists("DocType", doctype):
			print(f"[mypos_roles] Bỏ qua {doctype}: DocType không tồn tại")
			stats["skipped"] += 1
			continue
		try:
			if _ensure_doctype(doctype, stats):
				frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			stats["errors"] += 1
			_log(f"MYPOS: cấp quyền DocType {doctype} thất bại", raise_errors)

	try:
		_report_duplicates([dt for dt in _managed_doctypes() if frappe.db.exists("DocType", dt)], stats)
	except Exception:
		stats["errors"] += 1
		_log("MYPOS: kiểm dòng quyền trùng thất bại", raise_errors)

	print(
		"[mypos_roles] Role tạo mới: {roles}, DocType chép DocPerm chuẩn: {setup}, dòng Custom DocPerm thêm: {rows}, "
		"cờ quyền bật / tắt: {flags}, dòng thừa đã xóa: {dropped}, DocType bỏ qua: {skipped}, nhóm dòng trùng (chỉ báo): {duplicates}, lỗi: {errors}".format(**stats)
	)
	return stats
