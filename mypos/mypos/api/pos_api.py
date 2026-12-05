"""REST API cho giao diện POS (React/TSX).

Mọi hàm trong module này được Frappe v16 expose tự động tại:

    POST /api/method/mypos.mypos.api.pos_api.<tên_hàm>

Nguyên tắc (theo CLAUDE.md):
- Không hardcode tên thương hiệu / tên chi nhánh / tên Mode of Payment:
  mọi thứ đọc từ DocType cấu hình (Branch, POS Profile, Mode of Payment).
- Không sửa DocType lõi của ERPNext — chỉ dùng POS Invoice theo cách
  ERPNext vốn dùng (create/submit), tận dụng sẵn hook của app.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_system_timezone, getdate, now_datetime, nowdate

from ..doctype.branch_config.branch_config import (
    get_brand_info,
    resolve_pos_profile_name,
)
# Khách vãng lai: đọc từ POS Profile.custom_walk_in_customer (2026-11-24), không có tên Customer cố định.
from ..doctype.pos_profile_hooks.pos_profile_hooks import (
    all_walk_in_customers,
    get_walk_in_customer,
    is_walk_in,
    mark_walk_in,
    require_walk_in_customer,
)

ORDER_TYPES = ("Take Away", "Dine In")
ORDER_CHANNEL = "POS"
LEVELS = (50, 70, 100)
# Trạng thái pha chế: MỘT nơi ở doctype/pos_invoice_hooks/kitchen_status.py (bước tiến + trạng thái kết thúc).
from ..doctype.pos_invoice_hooks.kitchen_status import KITCHEN_FLOW, KITCHEN_TERMINAL_STATUSES, SOLD_STATUSES  # noqa: E402
# Tồn khả dụng + chặn bán vượt tồn (2026-11-29, docs/rules/stock.md).
from ..doctype.pos_invoice_hooks.stock_availability import cached_snapshot, check_invoice_stock  # noqa: E402
# Tên Item Attribute dùng làm size (khớp mypos_menu.py).
SIZE_ATTRIBUTE = "Size"

# ---------------------------------------------------------------------------
# Phân quyền màn POS theo role — NGUỒN DUY NHẤT (frontend đọc qua get_pos_config).
# Đổi quyền (vd. cho KITCHEN thấy cả 3 tab) chỉ sửa các hằng dưới đây.
# Khóa: "manager" | "cashier" | "kitchen" (xem _pos_roles). User nhiều role = hợp quyền.
# ---------------------------------------------------------------------------
ROLE_MANAGER = "POS MANAGER"
ROLE_CASHIER = "POS CASHIER"
ROLE_KITCHEN = "POS KITCHEN"
# Role ngoài app được tính là manager.
MANAGER_EQUIVALENT_ROLES = ("System Manager", "Administrator")

# Mục điều hướng: "sell" = Bán món (/), "orders" = Đơn hàng, "kitchen" = Pha chế.
NAV_ORDER = ["sell", "orders", "kitchen"]
NAV_BY_ROLE = {
	"manager": ["sell", "orders", "kitchen"],
	"cashier": ["sell", "orders", "kitchen"],
	"kitchen": ["kitchen"],
}
# Tab trạng thái được xem ở màn Pha chế.
KITCHEN_TABS_BY_ROLE = {
	"manager": ["Chưa làm", "Đã làm", "Đã hoàn thành"],
	"cashier": ["Đã làm", "Đã hoàn thành"],
	"kitchen": ["Chưa làm", "Đã hoàn thành"],
}
# Bước được chuyển (từ, sang).
KITCHEN_TRANSITIONS_BY_ROLE = {
	"manager": [("Chưa làm", "Đã làm"), ("Đã làm", "Đã hoàn thành")],
	"cashier": [("Đã làm", "Đã hoàn thành")],
	"kitchen": [("Chưa làm", "Đã làm")],
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pos_roles(user=None):
	"""{manager, cashier, kitchen} của user (System Manager / Administrator = manager)."""
	user = user or frappe.session.user
	roles = set(frappe.get_roles(user))
	return {
		"manager": user == "Administrator"
		or ROLE_MANAGER in roles
		or bool(roles.intersection(MANAGER_EQUIVALENT_ROLES)),
		"cashier": ROLE_CASHIER in roles,
		"kitchen": ROLE_KITCHEN in roles,
	}


def _union_by_role(mapping, roles, order):
	"""Hợp các danh sách trong mapping theo role đang có, giữ thứ tự `order`."""
	got = set()
	for key, enabled in roles.items():
		if enabled:
			got.update(mapping.get(key, []))
	return [x for x in order if x in got]


def _kitchen_tabs(roles=None):
	return _union_by_role(KITCHEN_TABS_BY_ROLE, roles or _pos_roles(), KITCHEN_FLOW)


def _kitchen_transitions(roles=None):
	roles = roles or _pos_roles()
	pairs = set()
	for key, enabled in roles.items():
		if enabled:
			pairs.update(KITCHEN_TRANSITIONS_BY_ROLE.get(key, []))
	return sorted(pairs, key=lambda p: KITCHEN_FLOW.index(p[0]))


def _require_pos_role(roles):
	if not any(roles.values()):
		frappe.throw(
			_("Tài khoản chưa được gán role POS (POS MANAGER / POS CASHIER / POS KITCHEN)."),
			frappe.PermissionError,
		)


def _require_sale_role():
	"""Chỉ thu ngân / quản lý được tạo đơn, thu tiền, hủy đơn.

	Cho phép: POS MANAGER, POS CASHIER, System Manager, Administrator (_pos_roles: hai role sau tính là
	manager). POS KITCHEN (kể cả khi vào được Desk) bị chặn.
	"""
	roles = _pos_roles()
	if not (roles["manager"] or roles["cashier"]):
		frappe.throw(
			_("Bạn không có quyền thực hiện thao tác bán hàng (cần role POS CASHIER hoặc POS MANAGER)."),
			frappe.PermissionError,
		)


def _get_pos_profile(branch_name=None, require_membership=False):
	"""Trả về POS Profile đang dùng.

	- Có `branch_name`: POS Profile đang bật của chi nhánh đó (`_branch_profile_name`), không có thì throw.
	- Không có: `resolve_pos_profile_name()` (POS Profile gán cho user, hoặc
	  POS Profile đang bật duy nhất; không xác định được thì throw). `require_membership`: xem resolve_pos_profile_name.
	"""
	if branch_name:
		profile_name = _branch_profile_name(branch_name)
		if not profile_name:
			frappe.throw(
				_("Chi nhánh {0} chưa có POS Profile đang bật. Vui lòng tạo POS Profile và gán Branch.").format(
					branch_name
				)
			)
	else:
		profile_name = resolve_pos_profile_name(require_membership=require_membership)

	return frappe.get_doc("POS Profile", profile_name)


def _branch_profile_name(branch_name):
	"""POS Profile đang bật của chi nhánh, chọn XÁC ĐỊNH khi có nhiều profile (2026-11-25):
	profile đang mở ca (A→Z) trước, không có thì profile đầu theo tên A→Z. Một profile -> không thêm truy vấn."""
	names = frappe.get_all(
		"POS Profile", filters={"branch": branch_name, "disabled": 0}, pluck="name", order_by="name asc"
	)
	if len(names) <= 1:
		return names[0] if names else None
	open_profiles = set(
		frappe.get_all(
			"POS Opening Entry",
			filters={"pos_profile": ["in", names], "status": "Open", "docstatus": 1},
			pluck="pos_profile",
		)
	)
	return next((n for n in names if n in open_profiles), names[0])


def _company_warnings(profile):
	"""Cảnh báo (không chặn) khi Branch.company khác POS Profile.company."""
	branch = getattr(profile, "branch", None)
	if not branch:
		return []
	branch_company = frappe.db.get_value("Branch", branch, "company")
	if not branch_company or branch_company == profile.company:
		return []
	msg = _("Chi nhánh {0} thuộc công ty {1}, nhưng POS Profile {2} thuộc công ty {3}.").format(
		branch, branch_company, profile.name, profile.company
	)
	frappe.log_error(title="MYPOS: lệch company Branch/POS Profile", message=msg)
	return [msg]


def _profile_payment_modes(profile):
	"""Mode of Payment của POS Profile (bảng Payments) — NGUỒN DUY NHẤT cho /pos, sinh QR, webhook, /order (2026-11-28).

	Thứ tự: dòng Default trước, rồi theo thứ tự dòng trong bảng. Không lấy mode ngoài profile, không sắp theo tên.
	Mode tắt hoặc chưa có tài khoản cho công ty của profile -> lỗi rõ (không âm thầm bỏ qua / thay mode khác).
	Mỗi phần tử: {name, label, type, account, has_account, default}.
	"""
	rows = [r for r in (profile.get("payments") or []) if r.mode_of_payment]
	if not rows:
		frappe.throw(
			_("POS Profile {0} chưa có phương thức thanh toán (bảng Payments). Vui lòng nhờ quản lý cấu hình.").format(
				profile.name
			)
		)
	rows = sorted(rows, key=lambda r: (0 if cint(r.get("default")) else 1, cint(r.idx)))
	names = [r.mode_of_payment for r in rows]
	info = {
		m.name: m
		for m in frappe.get_all(
			"Mode of Payment", filters={"name": ["in", names]}, fields=["name", "type", "enabled"]
		)
	}
	accounts = dict(
		frappe.get_all(
			"Mode of Payment Account",
			filters={"parent": ["in", names], "parenttype": "Mode of Payment", "company": profile.company},
			fields=["parent", "default_account"],
			as_list=True,
		)
	)
	result = []
	for r in rows:
		m = info.get(r.mode_of_payment)
		if not m or not cint(m.enabled):
			frappe.throw(
				_("Phương thức thanh toán {0} trong POS Profile {1} không tồn tại hoặc đang tắt.").format(
					r.mode_of_payment, profile.name
				)
			)
		account = accounts.get(r.mode_of_payment)
		if not account:
			frappe.throw(
				_(
					"Phương thức thanh toán {0} (POS Profile {1}) chưa có tài khoản mặc định cho công ty {2}. "
					"Vui lòng cấu hình trong Mode of Payment."
				).format(r.mode_of_payment, profile.name, profile.company)
			)
		result.append(
			{
				"name": m.name,
				"label": m.name,
				"type": m.type,
				"account": account,
				"has_account": True,
				"default": bool(cint(r.get("default"))),
			}
		)
	return result


MODE_TYPE_LABELS = {"Cash": "tiền mặt (Cash)", "Bank": "chuyển khoản (Bank)"}


def _resolve_mode_of_payment(profile, mode_of_payment=None, mode_type=None):
	"""Chọn Mode of Payment CHỈ trong bảng Payments của POS Profile.

	- mode_of_payment: phải nằm trong profile, không thì lỗi.
	- mode_type ("Cash" / "Bank"): mode đầu tiên cùng loại theo thứ tự _profile_payment_modes (Default trước, rồi thứ tự
	  dòng) — không viết cứng tên mode (white-label). Profile không có mode loại đó -> lỗi.
	- Không truyền gì: mode Default của profile (dòng đầu).
	"""
	modes = _profile_payment_modes(profile)
	if mode_of_payment:
		for mode in modes:
			if mode["name"] == mode_of_payment:
				if mode_type and mode["type"] != mode_type:
					frappe.throw(
						_("Phương thức thanh toán {0} không phải loại {1}.").format(
							mode_of_payment, MODE_TYPE_LABELS.get(mode_type, mode_type)
						)
					)
				return mode
		frappe.throw(
			_("Phương thức thanh toán {0} không thuộc POS Profile {1}.").format(mode_of_payment, profile.name)
		)
	if mode_type:
		for mode in modes:
			if mode["type"] == mode_type:
				return mode
		frappe.throw(
			_("POS Profile {0} chưa có phương thức thanh toán {1} trong bảng Payments. Vui lòng nhờ quản lý cấu hình.").format(
				profile.name, MODE_TYPE_LABELS.get(mode_type, mode_type)
			)
		)
	return modes[0]


def set_invoice_payment_mode(invoice, profile, mode_type):
	"""Đặt dòng thanh toán của đơn Draft = mode loại `mode_type` của POS Profile (1 dòng, giữ amount).

	Dùng cho "Thu tiền mặt" (Cash) và sinh QR / webhook SePay (Bank). Trả mode đã chọn."""
	mode = _resolve_mode_of_payment(profile, mode_type=mode_type)
	amount = flt(invoice.payments[0].amount) if invoice.get("payments") else 0
	invoice.set("payments", [])
	invoice.append(
		"payments", {"mode_of_payment": mode["name"], "amount": amount, "account": mode["account"], "type": mode["type"]}
	)
	return mode

def _level(value):
	"""Đường/đá chỉ nhận 50/70/100, mặc định 100. Trả chuỗi cho field Select."""
	try:
		v = int(flt(value))
	except Exception:
		v = 100
	return str(v if v in LEVELS else 100)

def _legacy_input(item, short, field):
	"""Giá trị đường/đá kiểu cũ nếu request gửi (khóa 'sugar'/'ice' hoặc 'sugar_level'/'ice_level')."""
	for key in (short, field):
		if item.get(key) not in (None, ""):
			return _level(item.get(key))
	return None


def _normalize_items(items):
	"""Chuẩn hóa danh sách món gửi từ giao diện.

	- Dòng KHÔNG có khóa "options" (frontend cũ): giữ nguyên hành vi cũ, đường/đá mặc định 100.
	- Dòng CÓ khóa "options" (kể cả rỗng): kiểm tra theo MYPOS Option Group áp dụng cho món,
	  lưu JSON vào POS Invoice Item.options; cột cũ chỉ ghi khi nhóm có legacy_field
	  (hoặc request gửi rõ sugar/ice). Không đổi giá (không phụ thu).
	"""
	from ..doctype.mypos_option_group.option_resolver import resolve_option_groups, validate_line_options

	if isinstance(items, str):
		items = frappe.parse_json(items)

	normalized, pending = [], []

	for item in items or []:
		if not isinstance(item, dict):
			continue

		item_code = (item.get("item_code") or "").strip()
		if not item_code:
			continue

		qty = flt(item.get("qty"))
		if qty <= 0:
			continue

		row = {
			"item_code": item_code,
			"qty": qty,
			"uom": item.get("uom") or "",
		}

		if "options" in item:
			for short, field in (("sugar", "sugar_level"), ("ice", "ice_level")):
				value = _legacy_input(item, short, field)
				if value is not None:
					row[field] = value
			pending.append((row, item.get("options")))
		else:
			row["sugar_level"] = _level(item.get("sugar"))
			row["ice_level"] = _level(item.get("ice"))

		# Không nhận warehouse từ client (2026-11-29): kho luôn là kho của POS Profile (_build_invoice), để kiểm tồn đúng kho.
		normalized.append(row)

	if pending:
		# Một lần giải quyết nhóm cho mọi dòng có options (không query trong vòng lặp).
		import json

		from ..doctype.mypos_option_group.option_resolver import item_names

		codes = [r["item_code"] for r, _raw in pending]
		groups_by_code = resolve_option_groups(codes)
		names = item_names(codes)
		for row, raw in pending:
			code = row["item_code"]
			options, legacy = validate_line_options(raw, groups_by_code.get(code, []), names.get(code) or code)
			row["options"] = json.dumps(options, ensure_ascii=False, separators=(",", ":"))
			row.update(legacy)

	return normalized


def _resolve_customer(profile, customer=None):
	"""Nhận MÃ Customer đã tồn tại; trống thì dùng khách vãng lai của POS Profile (chưa cấu hình -> lỗi)."""
	customer = str(customer or "").strip()
	if not customer:
		customer = require_walk_in_customer(profile)
	if not frappe.db.exists("Customer", customer):
		frappe.throw(
			_("Khách hàng {0} không tồn tại. Hãy chọn khách có sẵn hoặc tạo mới.").format(customer)
		)
	return customer


def _ensure_opening_entry(profile):
	"""Đảm bảo có POS Opening Entry 'Open' để tạo được POS Invoice.

	ERPNext bắt buộc điều này khi tạo POS Invoice
	(validate_pos_opening_entry trong erpnext/accounts/doctype/sales_invoice).

	Ưu tiên dùng lại phiên POS đang mở của user hiện tại (docstatus=1,
	status=Open); không lọc theo ngày — cho phép tái dùng phiên mở của
	người dùng (VD: mở app trên một máy tính ngày trước) mà không bị
	ERPNext phát hiện là "phiên đã cũ" (Outdated). Nếu chưa có phiên mở
	của user, tạo phiên mới.
	"""
	existing = frappe.get_all(
		"POS Opening Entry",
		filters={
			"pos_profile": profile.name,
			"user": frappe.session.user,
			"status": "Open",
			"docstatus": 1,
		},
		fields=["name", "period_start_date"],
		order_by="period_start_date desc",
		limit=1,
	)

	if existing:
		return existing[0].name

	try:
		opening = frappe.get_doc(
			{
				"doctype": "POS Opening Entry",
				"period_start_date": now_datetime(),
				"posting_date": nowdate(),
				"user": frappe.session.user,
				"pos_profile": profile.name,
				"company": profile.company,
				# ERPNext 16.61: balance_details là trường bắt buộc (thiếu -> MandatoryError). Mỗi Mode of Payment của
				# POS Profile một dòng, tiền đầu ca 0 (thu ngân chỉnh trên Desk nếu cần đếm tiền đầu ca).
				"balance_details": [
					{"mode_of_payment": p.mode_of_payment, "opening_amount": 0}
					for p in (profile.get("payments") or [])
					if p.mode_of_payment
				],
			}
		)
		opening.insert(ignore_permissions=True)
		opening.submit()
	except Exception as e:
		# Giữ lý do gốc (vd. "Ca của … chưa đóng", user không thuộc Applicable for Users — pos_shift_hooks).
		reason = frappe.utils.strip_html(str(e)).strip()
		frappe.clear_messages()
		frappe.throw(
			_(
				"Không mở được phiên POS cho POS Profile {0}. "
				"Vui lòng mở phiên POS (POS Opening Entry) trong Desk."
			).format(profile.name)
			+ (f" {_('Lý do')}: {reason}" if reason else "")
		)

	return opening.name


def _assign_buzzer(profile, buzzer=None):
	"""Gán thẻ bàn (kỹ thuật: MYPOS Buzzer) cho đơn Dine In. Thẻ do cashier chọn, được kiểm tra lại.

	2026-11-23: "đang dùng" tính theo ĐƠN CÒN GIỮ (Draft / đã thanh toán, pha chế chưa kết thúc) — không đọc field
	status của thẻ, để thẻ kẹt "Đang dùng" (dữ liệu cũ, sửa tay) không bị khóa mãi.
	"""
	branch = getattr(profile, "branch", None)
	if not branch:
		frappe.throw(_("POS Profile {0} chưa được gán chi nhánh nên chưa thể gán thẻ bàn.").format(profile.name))
	if not buzzer:
		frappe.throw(_("Đơn tại quán cần chọn thẻ bàn."))

	data = frappe.db.get_value("MYPOS Buzzer", buzzer, ["branch", "buzzer_number"], as_dict=True)
	if not data or data.branch != branch:
		frappe.throw(_("Thẻ bàn {0} không thuộc chi nhánh {1}.").format(buzzer, branch))

	holder = _held_buzzers([buzzer]).get(buzzer)
	if holder:
		frappe.throw(_("Thẻ bàn số {0} đang giữ cho đơn {1}.").format(data.buzzer_number, holder))
	return buzzer


def _held_buzzers(buzzers=None):
	"""{thẻ: đơn đang giữ}. Giữ = đơn Dine In docstatus 0/1 có thẻ, pha chế chưa kết thúc (đơn Cancelled = docstatus 2 không giữ).

	Nguồn sự thật duy nhất cho "thẻ đang dùng" (get_buzzers, _assign_buzzer)."""
	filters = {"order_type": "Dine In", "docstatus": ["in", [0, 1]], "buzzer": ["is", "set"]}
	if buzzers is not None:
		filters["buzzer"] = ["in", list(buzzers)]
	held = {}
	for r in frappe.get_all("POS Invoice", filters=filters, fields=["name", "buzzer", "custom_kitchen_status"],
			order_by="creation asc"):
		if (r.custom_kitchen_status or "") not in KITCHEN_TERMINAL_STATUSES:
			held.setdefault(r.buzzer, r.name)
	return held


def _buzzer_number(buzzer_name):
	if not buzzer_name:
		return None

	return frappe.db.get_value("MYPOS Buzzer", buzzer_name, "buzzer_number")


def _set_buzzer_numbers(rows, key="buzzer"):
	"""Gắn `buzzer_number` cho danh sách đơn bằng MỘT truy vấn (thay _buzzer_number từng đơn, 2026-11-25)."""
	names = list({r.get(key) for r in rows if r.get(key)})
	numbers = (
		dict(frappe.get_all("MYPOS Buzzer", filters={"name": ["in", names]}, fields=["name", "buzzer_number"], as_list=True))
		if names
		else {}
	)
	for r in rows:
		r["buzzer_number"] = numbers.get(r.get(key)) if r.get(key) else None
	return rows


def _size_labels(item_codes):
	"""{variant item_code: nhãn size} — một truy vấn cho cả đơn.

	Nhãn = abbr của Item Attribute Value, rỗng thì lấy attribute_value.
	Món không phải variant (hoặc không có thuộc tính Size) không có trong kết quả.
	"""
	codes = list({c for c in item_codes if c})
	if not codes:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT iva.parent AS item_code,
			COALESCE(NULLIF(iav.abbr, ''), iva.attribute_value) AS size
		FROM `tabItem Variant Attribute` iva
		INNER JOIN `tabItem` i
			ON i.name = iva.parent AND IFNULL(i.variant_of, '') != ''
		LEFT JOIN `tabItem Attribute Value` iav
			ON iav.parent = iva.attribute AND iav.attribute_value = iva.attribute_value
		WHERE iva.parenttype = 'Item'
			AND iva.attribute = %(attr)s
			AND iva.parent IN %(codes)s
		""",
		{"attr": SIZE_ATTRIBUTE, "codes": codes},
		as_dict=True,
	)
	return {r.item_code: r.size or "" for r in rows}


def _gift_names(item_codes):
	"""{item_code: tên hiển thị dòng HÀNG TẶNG} — "<tên món gốc> · <size>" cho biến thể (vd. "Cà phê sữa · M"),
	tên Item cho món thường. Size cùng nhãn với SizeModal / giỏ (`_size_labels`: abbr, rỗng thì attribute_value).

	Dòng tặng do ERPNext tự thêm (Pricing Rule tặng hàng) nên không có trong menu; chỉ dùng để hiển thị, không đổi
	item_code / giá / tồn kho. Hai truy vấn Item + một truy vấn size cho cả danh sách.
	"""
	codes = list({c for c in item_codes if c})
	if not codes:
		return {}
	items = frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "item_name", "variant_of"])
	templates = list({i.variant_of for i in items if i.variant_of})
	template_names = dict(frappe.get_all("Item", filters={"name": ["in", templates]},
		fields=["name", "item_name"], as_list=True)) if templates else {}
	sizes = _size_labels(codes)
	out = {}
	for i in items:
		base = (template_names.get(i.variant_of) if i.variant_of else None) or i.item_name or i.name
		size = sizes.get(i.name, "")
		out[i.name] = f"{base} · {size}" if size else base
	return out


def _apply_gift_names(lines, code_key="item_code"):
	"""Dòng có `is_free_item`: `item_name` = tên hàng tặng (`_gift_names`), `size` = "" (size đã nằm trong tên, tránh in lặp)."""
	gifts = [ln for ln in lines if cint(ln.get("is_free_item"))]
	if not gifts:
		return lines
	names = _gift_names([ln.get(code_key) for ln in gifts])
	for ln in gifts:
		ln["item_name"] = names.get(ln.get(code_key)) or ln.get("item_name") or ln.get(code_key)
		if "size" in ln:
			ln["size"] = ""
	return lines

def _record_redemption(invoice, points=None):
	"""Ghi dòng điểm âm khi đơn có đổi điểm."""
	if points is None:
		points = invoice.get("redeemed_points")
	points = int(flt(points))
	if points <= 0 or not invoice.customer:
		return

	lp = frappe.db.get_value("Customer", invoice.customer, "loyalty_program")
	if not lp:
		return

	# Chống ghi trùng nếu hàm bị gọi lại
	if frappe.db.exists("Loyalty Point Entry", {
		"invoice_type": "POS Invoice", "invoice": invoice.name, "loyalty_points": ["<", 0],
	}):
		return

	entry = frappe.new_doc("Loyalty Point Entry")
	entry.loyalty_program = lp
	entry.customer = invoice.customer
	entry.invoice_type = "POS Invoice"
	entry.invoice = invoice.name
	entry.loyalty_points = -points
	entry.purchase_amount = 0
	entry.posting_date = invoice.posting_date
	# Hạn dòng âm = hạn của điểm tích (posting_date + expiry_duration), để ERPNext
	# không bỏ dòng âm khỏi số dư từ ngày hôm sau.
	duration = cint(frappe.db.get_value("Loyalty Program", lp, "expiry_duration")) or 365
	entry.expiry_date = add_days(invoice.posting_date, duration)
	entry.company = invoice.company
	entry.discretionary_reason = f"Đổi điểm trên hóa đơn {invoice.name}"
	entry.insert(ignore_permissions=True)


def _loyalty_info(customer, company, order_total=0, walk_in=None):
	"""Thông tin tích điểm của khách; None nếu là khách vãng lai (`walk_in` của POS Profile) hoặc chưa có chương trình.

	max_redeem_points = min(điểm hiện có, floor(order_total / conversion_factor)).
	"""
	if not customer or (walk_in and customer == walk_in):
		return None

	lp = frappe.db.get_value("Customer", customer, "loyalty_program")
	if not lp:
		return None

	from erpnext.accounts.doctype.loyalty_program.loyalty_program import (
		get_loyalty_program_details_with_points,
	)

	details = get_loyalty_program_details_with_points(customer, loyalty_program=lp, company=company)
	points = int(flt(details.get("loyalty_points")))
	cf = flt(frappe.db.get_value("Loyalty Program", lp, "conversion_factor"))
	by_total = int(flt(order_total) // cf) if cf > 0 else 0

	return {
		"program": lp,
		"tier_name": details.get("tier_name") or "",
		"loyalty_points": points,
		"total_spent": flt(details.get("total_spent")),
		"conversion_factor": cf,
		"collection_factor": flt(details.get("collection_factor")),
		"max_redeem_points": max(0, min(points, by_total)),
	}


def _apply_redemption(invoice, customer, company, redeem_points, walk_in=None):
	"""Đổi điểm = giảm thẳng trên Grand Total (gọi sau _build_invoice, trước insert).

	Tổng làm gốc là grand_total SAU Pricing Rule. Không dùng redeem_loyalty_points gốc
	của ERPNext; dòng điểm âm ghi ở on_submit.
	"""
	redeem = int(flt(redeem_points))
	if redeem <= 0:
		return

	pre_total = flt(invoice.grand_total)
	info = _loyalty_info(customer, company, pre_total, walk_in)
	if not info:
		frappe.throw(
			_("Khách {0} chưa tham gia chương trình tích điểm, không đổi điểm được.").format(customer)
		)

	if redeem > info["max_redeem_points"]:
		frappe.throw(
			_(
				"Chỉ đổi được tối đa {0} điểm (khách có {1} điểm, 1 điểm = {2} {3}, đơn {4} {3})."
			).format(
				info["max_redeem_points"],
				info["loyalty_points"],
				info["conversion_factor"],
				invoice.currency,
				pre_total,
			)
		)

	# 2026-12-05: điểm cộng vào discount_amount CÙNG phần luật giảm trên hóa đơn (apply_transaction_discount), không ghi đè nhau.
	invoice.redeemed_points = redeem
	apply_transaction_discount(invoice)
	# Gốc đổi điểm = Grand Total sau luật + phụ thu (dòng Actual). Không cho tổng âm.
	if flt(invoice.grand_total) < 0:
		frappe.throw(_("Số điểm đổi vượt tổng tiền đơn ({0} {1}).").format(pre_total, invoice.currency))

# ---------------------------------------------------------------------------
# API giao diện
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_pos_config(branch_name=None):
	"""Thông tin cấu hình cho giao diện: thương hiệu, POS Profile, phương thức thanh toán, quyền."""
	roles = _pos_roles()
	# User chỉ có POS KITCHEN phải thuộc Applicable for Users của POS Profile (D1, 2026-11-25): báo lỗi rõ ràng.
	kitchen_only = roles["kitchen"] and not roles["cashier"] and not roles["manager"]
	profile = _get_pos_profile(branch_name, require_membership=kitchen_only)
	walk_in = get_walk_in_customer(profile)
	warnings = _company_warnings(profile)
	if not walk_in:
		from ..doctype.pos_profile_hooks.pos_profile_hooks import WALK_IN_MISSING_MSG

		warnings.append(_(WALK_IN_MISSING_MSG))

	return {
		"brand": get_brand_info(getattr(profile, "branch", None) or branch_name),
		"branch": getattr(profile, "branch", None),
		"profile": {
			"name": profile.name,
			"company": profile.company,
			"warehouse": profile.warehouse or "",
			"currency": profile.currency
			or frappe.db.get_value("Company", profile.company, "default_currency"),
			# Field chuẩn ERPNext (màn POS gốc) — app KHÔNG dùng làm khách vãng lai, giữ khóa để tương thích.
			"customer": profile.customer or "",
			# Khách vãng lai của profile (custom_walk_in_customer); "" -> chưa cấu hình, tạo đơn không chọn khách bị chặn.
			"walk_in_customer": walk_in,
			"walk_in_configured": bool(walk_in),
			"selling_price_list": profile.get("selling_price_list") or "",
		},
		# Chỉ mode trong bảng Payments của POS Profile, Default đứng đầu (frontend lấy phần tử đầu làm mặc định).
		"payment_modes": _profile_payment_modes(profile),
		"warnings": warnings,
		# Phân quyền màn POS (rỗng hết nếu user không có role POS -> frontend chặn).
		"roles": roles,
		"nav": _union_by_role(NAV_BY_ROLE, roles, NAV_ORDER),
		"kitchen_tabs": _kitchen_tabs(roles),
		"kitchen_transitions": [{"from": a, "to": b} for a, b in _kitchen_transitions(roles)],
		# Múi giờ site (System Settings): frontend so "Hôm nay/Hôm qua" theo múi này.
		"time_zone": get_system_timezone(),
		# Draft kênh khác QR tự hủy sau số phút này (order_cancel.POS_DRAFT_AUTO_CANCEL_MINUTES) — Orders hiện giờ tự hủy.
		"pos_draft_auto_cancel_minutes": _pos_draft_auto_cancel_minutes(),
	}


def _pos_draft_auto_cancel_minutes():
	from ..doctype.pos_invoice_hooks.order_cancel import POS_DRAFT_AUTO_CANCEL_MINUTES

	return POS_DRAFT_AUTO_CANCEL_MINUTES


@frappe.whitelist()
def get_menu_items(price_list=None):
	"""Danh sách menu (nhóm món) để hiển thị trên màn hình chọn món.

	Không truyền price_list (màn /pos): chỉ menu theo Price List bán của POS Profile đang dùng (2026-11-28). Trước đây
	trả MỌI menu -> site nhiều chi nhánh hiện món trùng và frontend lấy Price List của "menu đầu tiên" (không cố định).
	Profile chưa có Price List bán -> lỗi rõ.
	"""
	from ..doctype.mypos_menu.mypos_menu import MYPOSMenu

	if not price_list:
		roles = _pos_roles()
		kitchen_only = roles["kitchen"] and not roles["cashier"] and not roles["manager"]
		profile = _get_pos_profile(require_membership=kitchen_only)
		price_list = profile.get("selling_price_list")
		if not price_list:
			frappe.throw(
				_("POS Profile {0} chưa có Price List bán (Selling Price List). Vui lòng nhờ quản lý cấu hình.").format(
					profile.name
				)
			)
	return MYPOSMenu.get_menu_with_items(price_list=price_list)


@frappe.whitelist()
def get_buzzers(branch_name=None):
	"""Danh sách thẻ bàn kèm trạng thái thực tế cho popup chọn thẻ.

	status trả về tính theo đơn còn giữ ("Đang dùng" / "Sẵn sàng"), không theo field status lưu trên thẻ."""
	profile = _get_pos_profile(branch_name)
	branch = getattr(profile, "branch", None)
	if not branch:
		# Không bao giờ lọc rỗng (= thẻ của mọi chi nhánh).
		frappe.throw(_("POS Profile {0} chưa được gán chi nhánh nên chưa thể gán thẻ bàn.").format(profile.name))

	buzzers = frappe.get_all(
		"MYPOS Buzzer",
		filters={"branch": branch},
		fields=["name", "buzzer_number", "status", "branch"],
		order_by="buzzer_number asc",
	)

	# Thẻ đang bị đơn chưa kết thúc giữ (Draft hoặc đã thanh toán, pha chế chưa xong).
	held = _held_buzzers([b.name for b in buzzers]) if buzzers else {}

	for b in buzzers:
		b["used_by"] = held.get(b.name)
		b["available"] = b.name not in held
		b["status"] = "Đang dùng" if b["used_by"] else "Sẵn sàng"
	return buzzers

@frappe.whitelist()
def search_customers(query=None, limit=8):
	query = str(query or "").strip()
	if not query:
		return []

	digits = "".join(ch for ch in query if ch.isdigit())
	is_phone = len(digits) >= 3 and len(digits) >= len(query.replace(" ", "")) - 1

	if is_phone:
		or_filters = [["mobile_number", "like", f"%{digits}%"]]
	else:
		or_filters = [
			["customer_name", "like", f"%{query}%"],
			["mobile_number", "like", f"%{query}%"],
		]

	filters = {"disabled": 0}
	# Khách vãng lai (của mọi POS Profile) không phải khách thật -> không hiện ở tìm khách.
	walk_ins = all_walk_in_customers()
	if walk_ins:
		filters["name"] = ["not in", sorted(walk_ins)]

	rows = frappe.get_all(
		"Customer",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "customer_name", "mobile_number"],
		order_by="modified desc",
		limit=min(int(limit), 20),
	)
	return [
		{"name": r.name, "customer_name": r.customer_name, "mobile_no": r.mobile_number}
		for r in rows
	]


@frappe.whitelist()
def get_customer_loyalty(customer, order_total=0):
	"""Điểm tích lũy của khách cho màn POS.

	Khách vãng lai của POS Profile hoặc chưa có chương trình -> {"enrolled": False}.
	"""
	profile = _get_pos_profile()
	info = _loyalty_info(customer, profile.company, order_total, get_walk_in_customer(profile))
	if not info:
		return {"enrolled": False}
	return {"enrolled": True, **info}


@frappe.whitelist()
def create_customer(customer_name, mobile_no=None):
	customer_name = str(customer_name or "").strip()
	mobile_no = "".join(ch for ch in str(mobile_no or "") if ch.isdigit() or ch == "+")

	if not customer_name:
		frappe.throw(_("Vui lòng nhập tên khách hàng."))
	if not mobile_no:
		frappe.throw(_("Vui lòng nhập số điện thoại để tránh nhầm khách trùng tên."))
	if frappe.db.exists("Customer", {"mobile_number": mobile_no}):
		frappe.throw(_("Số điện thoại {0} đã có khách hàng.").format(mobile_no))

	doc = frappe.new_doc("Customer")
	doc.customer_name = customer_name
	doc.customer_type = "Individual"
	doc.customer_group = (
		frappe.db.get_single_value("Selling Settings", "customer_group") or "Individual"
	)
	doc.territory = (
		frappe.db.get_single_value("Selling Settings", "territory") or "All Territories"
	)
	doc.mobile_number = mobile_no
	doc.insert(ignore_permissions=True)
	return {
		"name": doc.name,
		"customer_name": doc.customer_name,
		"mobile_no": doc.mobile_number,
	}

@frappe.whitelist()
def create_draft_order(
	items,
	order_type,
	customer_name=None,
	mode_of_payment=None,
	branch_name=None,
	price_list=None,
	order_note=None,
	buzzer=None,
	redeem_points=0,
):
	"""Tạo đơn Draft; thử lại khi tranh chấp khóa (xem _create_draft_order_once)."""
	_require_sale_role()
	return retry_on_lock_conflict(
		lambda: _create_draft_order_once(
			items, order_type, customer_name, mode_of_payment, branch_name, price_list, order_note, buzzer, redeem_points
		)
	)


def retry_on_lock_conflict(fn, attempts=3):
	"""Chạy lại fn trong giao dịch MỚI khi MariaDB báo xung đột khóa (2026-11-29, docs/rules/stock.md §3).

	Hai thu ngân cùng bán một món: người sau đọc khóa sau khi người trước commit; MariaDB bật innodb_snapshot_isolation trả lỗi 1020
	"Record has changed since last read" (Frappe đổi thành QueryDeadlockError) thay vì đọc bản mới. Rollback rồi chạy lại -> snapshot mới
	thấy đơn của người trước -> chặn đúng bằng MyposStockError. Hết lượt -> lỗi tiếng Việt.
	"""
	for attempt in range(attempts):
		try:
			return fn()
		except frappe.QueryDeadlockError:
			frappe.db.rollback()
			frappe.clear_messages()
			if attempt == attempts - 1:
				frappe.throw(_("Máy khác vừa tạo đơn cùng lúc. Vui lòng bấm tạo đơn lại."))


def _create_draft_order_once(
	items,
	order_type,
	customer_name=None,
	mode_of_payment=None,
	branch_name=None,
	price_list=None,
	order_note=None,
	buzzer=None,
	redeem_points=0,
):
	"""Tạo POS Invoice ở trạng thái Draft từ giỏ hàng.

	- Thanh toán tại quầy: đơn được tạo Draft, nhân viên thu tiền ở màn Orders.
	- Thanh toán QR: đơn được tạo Draft, sinh mã VietQR, webhook SePay sẽ submit.
	- redeem_points > 0: đổi điểm thành giảm giá trên Grand Total (xem _apply_redemption).
	- Pricing Rule (CTKM) do ERPNext tự áp; điểm đổi tối đa tính trên tổng SAU luật.
	"""
	rows = _normalize_items(items)
	if not rows:
		frappe.throw(_("Chưa chọn món nào để tạo đơn."))

	if order_type not in ORDER_TYPES:
		frappe.throw(_("Loại đơn không hợp lệ."))

	profile = _get_pos_profile(branch_name)
	mode = _resolve_mode_of_payment(profile, mode_of_payment)
	effective_price_list = _require_price_list(price_list)
	customer = _resolve_customer(profile, customer_name)

	_ensure_opening_entry(profile)

	invoice = _build_invoice(profile, rows, order_type, customer, effective_price_list, mode, order_note)
	_apply_redemption(invoice, customer, profile.company, redeem_points, get_walk_in_customer(profile))

	if order_type == "Dine In":
		invoice.buzzer = _assign_buzzer(profile, buzzer)

	# Chặn bán vượt tồn khả dụng (khóa Bin trong cùng giao dịch, docs/rules/stock.md §3).
	check_invoice_stock(invoice)

	try:
		invoice.insert(ignore_permissions=True)
	except frappe.QueryDeadlockError:
		raise  # retry_on_lock_conflict chạy lại trong giao dịch mới
	except Exception as exc:
		frappe.throw(_("Không tạo được đơn: {0}").format(str(exc)))

	invoice.reload()
	# Màn khách (/pos/customer) chuyển sang hiện đơn vừa tạo (sau commit; lỗi không chặn tạo đơn).
	from .customer_display_api import touch_order

	touch_order(invoice.name, profile.name)

	return {
		"invoice_name": invoice.name,
		"order_type": order_type,
		"grand_total": flt(invoice.grand_total),
		"amount": flt(invoice.rounded_total or invoice.grand_total),
		"currency": invoice.currency,
		"qty_sum": sum(flt(row.qty) for row in invoice.items),
		"buzzer_number": _buzzer_number(invoice.buzzer),
	}


@frappe.whitelist()
def preview_pricing(items, customer=None, price_list=None, redeem_points=0, display=0):
	"""Xem trước giá sau CTKM (Pricing Rule) và đổi điểm — dựng hóa đơn trong bộ nhớ, không ghi DB.

	Trả về từng dòng (giá gốc, giá sau luật, % giảm, số tiền tiết kiệm, luật áp dụng,
	cờ quà tặng) cùng các tổng và mức đổi điểm tối đa theo tổng sau luật.
	display=1 (màn POS): lưu kết quả đã tính cho màn khách (customer_display_api.touch_cart), không thêm request.
	"""
	rows = _normalize_items(items)
	if not rows:
		frappe.throw(_("Chưa chọn món nào để tạo đơn."))

	profile = _get_pos_profile()
	mode = _resolve_mode_of_payment(profile)
	effective_price_list = _require_price_list(price_list)
	cust = _resolve_customer(profile, customer)

	capture = {} if cint(display) else None
	result = _pricing_preview(profile, rows, cust, effective_price_list, mode, redeem_points, capture=capture)
	if capture:
		from .customer_display_api import touch_cart

		touch_cart(profile, capture["invoice"], cust, capture.get("loyalty"))
	return result


def _pricing_preview(profile, rows, cust, effective_price_list, mode, redeem_points=0, capture=None):
	"""Lõi của preview_pricing (dùng chung cho POS và web đặt món QR). Không ghi DB.

	capture (dict, tùy chọn): nhận lại hóa đơn tạm + thông tin điểm để dựng màn khách mà không tính lại.
	"""
	from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules

	walk_in = get_walk_in_customer(profile)
	invoice = _build_invoice(profile, rows, "Take Away", cust, effective_price_list, mode)
	after_rules = flt(invoice.grand_total)
	info = _loyalty_info(cust, profile.company, after_rules, walk_in)
	_apply_redemption(invoice, cust, profile.company, redeem_points, walk_in)
	if capture is not None:
		capture["invoice"] = invoice
		capture["loyalty"] = info

	rules_by_row = [get_applied_pricing_rules(row.get("pricing_rules")) for row in invoice.items]
	names = sorted({n for rules in rules_by_row for n in rules})
	titles = {}
	if names:
		titles = {
			r.name: r.title or r.name
			for r in frappe.get_all(
				"Pricing Rule", filters={"name": ["in", names]}, fields=["name", "title"]
			)
		}

	out_items, total_before = [], 0
	for row, rules in zip(invoice.items, rules_by_row):
		free = cint(row.get("is_free_item"))
		plr = flt(row.price_list_rate)
		rate = 0 if free else flt(row.rate)
		if not free:
			total_before += plr * flt(row.qty)
		out_items.append(
			{
				"item_code": row.item_code,
				"qty": flt(row.qty),
				"price_list_rate": plr,
				"rate": rate,
				"discount_percentage": flt(row.discount_percentage),
				"saved": (plr - rate) * flt(row.qty),
				"rules": [{"name": n, "title": titles.get(n, n)} for n in rules],
				"is_free_item": free,
				# Tên hiển thị (dòng tặng không có trong menu nên frontend không tự tra được tên).
				"item_name": row.get("item_name") or row.item_code,
			}
		)
	_apply_gift_names(out_items)

	return {
		"items": out_items,
		"total_before": total_before,
		"total_discount_rules": total_before - flt(invoice.total),
		# discount_amount = phần luật giảm trên hóa đơn + phần điểm (discount_parts); trước 2026-12-05 coi toàn bộ là "đổi điểm".
		"loyalty_discount": discount_parts(invoice)[1],
		"transaction_discount": discount_parts(invoice)[0],
		"transaction_discount_label": discount_parts(invoice)[2],
		"total_surcharge": flt(_invoice_surcharge(invoice)),
		"grand_total": flt(invoice.grand_total),
		"max_redeem_points": info["max_redeem_points"] if info else 0,
	}


def _require_price_list(price_list):
	"""Price List bắt buộc — lấy từ menu đang chọn, không fallback sang POS Profile."""
	if not price_list:
		frappe.throw(_("Thiếu Price List của menu."))
	return str(price_list).strip()


def _build_invoice(profile, rows, order_type, customer, price_list, mode, order_note=""):
	"""Dựng POS Invoice trong bộ nhớ (CHƯA insert) và để ERPNext tự áp Pricing Rule.

	Không gán rate/price_list_rate: set_missing_values chỉ điền field đang trống.
	Vẫn chặn template và món chưa có giá trong Price List của menu.
	"""
	from ..doctype.mypos_menu.mypos_menu import MYPOSMenu

	invoice = _new_invoice_header(profile, order_type, customer, price_list, mode, order_note)
	# Cờ "Gửi pha chế" của dòng MYPOS Menu, ghi lên dòng hóa đơn lúc tạo đơn (2026-11-29, docs/rules/stock.md §5).
	has_flag = frappe.get_meta("POS Invoice Item").has_field("custom_send_to_kitchen")
	flags = MYPOSMenu.kitchen_flags(price_list, [r.get("item_code") for r in rows]) if has_flag else {}

	for row in rows:
		row = dict(row)
		code = (
			row.get("item_code")
			or row.get("item")
			or row.get("name")
			or row.get("item_name")
			or row.get("id")
		)
		if not code or not frappe.db.exists("Item", code):
			frappe.throw(
				_("Không xác định được mã món từ dòng giỏ hàng: {0}").format(
					frappe.as_json(row)
				)
			)

		item = frappe.db.get_value(
			"Item",
			code,
			["stock_uom", "item_name", "has_variants", "variant_of"],
			as_dict=True,
		)
		if not item.stock_uom:
			frappe.throw(_("Món {0} chưa có đơn vị tính (Stock UOM).").format(code))

		# Template không được tạo đơn trực tiếp — bắt chọn size trước.
		if item.has_variants and not item.variant_of:
			frappe.throw(
				_("Món {0} cần chọn size.").format(item.item_name or code)
			)

		# Lấy rate từ Item Price theo ĐÚNG Price List của menu đang dùng.
		# Không fallback sang giá khác; không có thì throw nêu tên món và size.
		rate = MYPOSMenu.get_price_for_item(code, price_list)
		if rate is None:
			frappe.throw(
				_(
					"Món {0} ({1}) chưa có giá trong Price List của menu. "
					"Vui lòng chọn size đã có giá hoặc nhập giá trong Desk."
				).format(item.item_name or code, code)
			)

		row["item_code"] = code
		row["item_name"] = row.get("item_name") or item.item_name
		row["uom"] = item.stock_uom
		row["stock_uom"] = item.stock_uom
		row["conversion_factor"] = 1
		row["warehouse"] = profile.warehouse or ""
		if has_flag:
			row["custom_send_to_kitchen"] = flags.get(code, 1)
		# Không gán rate/price_list_rate — ERPNext lấy giá theo Price List và áp CTKM.
		invoice.append("items", row)

	invoice.set_missing_values()
	# CTKM theo TỔNG qty mỗi mã trong hóa đơn (cùng món tách dòng vì khác tùy chọn).
	_apply_rules_on_total_qty(invoice, profile, order_type, customer, price_list, mode)
	invoice.calculate_taxes_and_totals()
	# Phụ thu tùy chọn món (topping): cộng SAU CTKM, một dòng Taxes and Charges kiểu Actual.
	_apply_option_surcharge(invoice, profile)
	# Luật giảm trên CẢ hóa đơn (Pricing Rule apply_on Transaction) — cùng hàm với lúc lưu (hook validate) -> preview = đơn.
	apply_transaction_discount(invoice)
	return invoice


def _points_value(invoice):
	"""Tiền của điểm đã đổi = redeemed_points × conversion_factor (Loyalty Program của khách), làm tròn theo precision discount_amount."""
	points = int(flt(invoice.get("redeemed_points")))
	if points <= 0 or not invoice.get("customer"):
		return 0.0
	lp = frappe.db.get_value("Customer", invoice.customer, "loyalty_program")
	cf = flt(frappe.db.get_value("Loyalty Program", lp, "conversion_factor")) if lp else 0
	return flt(points * cf, invoice.precision("discount_amount"))


def apply_transaction_discount(doc):
	"""Giảm trên cả hóa đơn = luật Pricing Rule `apply_on = Transaction` + tiền điểm đã đổi (2026-12-05, docs/rules/options.md §10).

	MỘT nơi tính, dùng cho preview (/pos, /order), tạo đơn và MỌI lần lưu (hook validate chạy sau validate của ERPNext):
	1. Xóa giảm cấp hóa đơn cũ, tính lại tổng.
	2. Gọi chính hàm ERPNext `apply_pricing_rule_on_transaction` (ngưỡng so `doc.total` = tổng món sau CTKM theo món, hàng tặng = 0,
	   chưa gồm phụ thu; lọc ngày hiệu lực / bật tắt / Company / Price List / khách) -> phần luật nằm ở additional_discount_percentage
	   hoặc discount_amount theo luật. ERPNext áp lại đúng hàm này khi lưu nên không cộng chồng.
	3. Có điểm: discount_amount = phần luật + tiền điểm, additional_discount_percentage = 0 (một khoản, tách lại bằng `discount_parts`).
	Không chạy cho đơn trả hàng / đã hủy. ignore_pricing_rule -> chỉ phần điểm.
	"""
	if doc.get("is_return") or cint(doc.docstatus) == 2:
		return
	points = _points_value(doc)
	doc.additional_discount_percentage = 0
	doc.discount_amount = 0
	doc.calculate_taxes_and_totals()
	if not cint(doc.get("ignore_pricing_rule")):
		from erpnext.accounts.doctype.pricing_rule.utils import apply_pricing_rule_on_transaction

		apply_pricing_rule_on_transaction(doc)
	if points:
		rule_part = flt(doc.discount_amount)
		doc.apply_discount_on = doc.get("apply_discount_on") or "Grand Total"
		doc.additional_discount_percentage = 0
		doc.discount_amount = flt(rule_part + points, doc.precision("discount_amount"))
		doc.calculate_taxes_and_totals()


def discount_parts(doc):
	"""Tách discount_amount: (phần luật, phần điểm, nhãn luật). Phần điểm = min(tiền điểm, discount_amount); phần luật = phần còn lại
	-> luật + điểm luôn đúng bằng discount_amount (không lệch 1 đồng khi làm tròn)."""
	total = flt(doc.get("discount_amount"))
	points = min(_points_value(doc), total) if total > 0 else 0.0
	rule = flt(total - points, doc.precision("discount_amount")) if total > 0 else 0.0
	label = ""
	if rule > 0:
		names = [d.pricing_rule for d in doc.get("pricing_rules") or [] if d.get("pricing_rule") and not d.get("item_code")
			and not d.get("child_docname")]
		rows = frappe.get_all("Pricing Rule", filters={"name": ["in", names]},
			fields=["name", "title", "discount_percentage"]) if names else []
		parts = []
		for r in rows:
			pct = flt(r.discount_percentage)
			parts.append(f"{r.title or r.name}" if not pct else f"{pct:g}% · {r.title or r.name}")
		label = ", ".join(parts)
	return rule, points, label


def reapply_transaction_discount(doc):
	"""doc_events POS Invoice `validate` (sau ERPNext + sau reapply_total_qty_rules): áp lại giảm cấp hóa đơn + điểm (apply_transaction_discount)."""
	if doc.get("is_return") or cint(doc.docstatus) == 2:
		return
	before = (flt(doc.discount_amount), flt(doc.additional_discount_percentage), flt(doc.grand_total))
	apply_transaction_discount(doc)
	if before == (flt(doc.discount_amount), flt(doc.additional_discount_percentage), flt(doc.grand_total)):
		return
	if hasattr(doc, "set_pos_paid_amount"):
		doc.set_pos_paid_amount()
	if hasattr(doc, "validate_change_amount"):
		doc.validate_change_amount()


def _new_invoice_header(profile, order_type, customer, price_list, mode, order_note=""):
	"""POS Invoice mới (chưa có dòng) với header + thanh toán + Price List, bật Pricing Rule."""
	invoice = frappe.new_doc("POS Invoice")
	invoice.is_pos = 1
	invoice.pos_profile = profile.name
	invoice.customer = customer
	invoice.company = profile.company
	invoice.currency = profile.currency or frappe.db.get_value(
		"Company", profile.company, "default_currency"
	)
	invoice.transaction_date = nowdate()
	invoice.posting_date = nowdate()
	invoice.set_warehouse = profile.warehouse or ""
	invoice.order_type = order_type
	invoice.order_channel = ORDER_CHANNEL

	invoice.order_note = str(order_note or "").strip()[:500]

	# Phương thức thanh toán do nhân viên chọn — set sẵn để ERPNext không
	# ghi đè bằng danh sách MoP của POS Profile.
	invoice.set("payments", [])
	invoice.append(
		"payments",
		{
			"mode_of_payment": mode["name"],
			"amount": 0,
			"account": mode["account"],
			"type": mode["type"],
		},
	)

	# Giá theo đúng Price List của menu; bật Pricing Rule (CTKM).
	invoice.selling_price_list = price_list
	invoice.ignore_pricing_rule = 0
	return invoice


# Field giá/luật chép từ dòng tạm (qty tổng) sang các dòng thật cùng mã.
_RULE_FIELDS = (
	"pricing_rules", "discount_percentage", "discount_amount", "rate",
	"margin_type", "margin_rate_or_amount", "rate_with_margin",
)


# ---------------------------------------------------------------------------
# Phụ thu tùy chọn món (MYPOS Option Value.extra_price) — 2026-11-17
# ---------------------------------------------------------------------------
# Nhận diện dòng phụ thu trong bảng taxes: charge_type Actual + mô tả cố định (không thêm Custom Field).
SURCHARGE_DESCRIPTION = "Phụ thu tùy chọn món"


def _invoice_surcharge(invoice):
	"""Tổng phụ thu = Σ qty × phụ thu mỗi đơn vị (snapshot trong JSON options), bỏ dòng tặng."""
	from ..doctype.mypos_option_group.option_resolver import line_surcharge

	return sum(
		flt(row.qty) * line_surcharge(row.get("options"))
		for row in invoice.items
		if not cint(row.get("is_free_item"))
	)


def _is_surcharge_row(tax):
	return tax.charge_type == "Actual" and (tax.description or "") == SURCHARGE_DESCRIPTION


def _surcharge_account(profile):
	"""Tài khoản doanh thu cho dòng phụ thu: POS Profile.income_account -> Company.default_income_account."""
	account = profile.get("income_account") or frappe.db.get_value(
		"Company", profile.company, "default_income_account"
	)
	if not account:
		frappe.throw(
			_(
				"Chưa cấu hình tài khoản doanh thu cho phụ thu tùy chọn món: điền Income Account ở POS Profile {0} "
				"hoặc Default Income Account của công ty {1}."
			).format(profile.name, profile.company)
		)
	return account


def _apply_option_surcharge(invoice, profile):
	"""Cộng phụ thu tùy chọn món vào ĐÚNG MỘT dòng Taxes and Charges kiểu Actual (sau CTKM).

	- Idempotent: gọi nhiều lần không nhân đôi (luôn tính lại từ JSON options, cập nhật dòng cũ).
	- Tổng = 0 -> xóa dòng phụ thu cũ nếu có (đơn không topping có giá: số liệu như trước).
	- Dòng Actual không chịu thuế % của mẫu thuế; không bị Pricing Rule giảm; Grand Total gồm phụ thu
	  nên đổi điểm (giảm trên Grand Total) tính trên tổng sau luật + phụ thu.
	- ERPNext không tính lại số tiền của dòng Actual khi save/submit, nên phụ thu không bị ghi đè.
	"""
	total = flt(_invoice_surcharge(invoice), invoice.precision("grand_total"))
	others = [t for t in invoice.get("taxes") or [] if not _is_surcharge_row(t)]
	existing = [t for t in invoice.get("taxes") or [] if _is_surcharge_row(t)]

	if total <= 0:
		if existing:
			invoice.set("taxes", others)
			for i, t in enumerate(invoice.taxes, 1):
				t.idx = i
			invoice.calculate_taxes_and_totals()
		return

	row = existing[0] if existing else None
	if row is None:
		row = invoice.append("taxes", {"charge_type": "Actual", "description": SURCHARGE_DESCRIPTION})
	row.account_head = _surcharge_account(profile)
	row.cost_center = row.cost_center or profile.get("cost_center") or frappe.db.get_value(
		"Company", profile.company, "cost_center"
	)
	row.rate = 0
	row.included_in_print_rate = 0
	row.tax_amount = total
	if len(existing) > 1:  # dọn bản trùng (nếu có) — giữ một dòng
		invoice.set("taxes", others + [row])
	for i, t in enumerate(invoice.taxes, 1):
		t.idx = i
	invoice.calculate_taxes_and_totals()


def _apply_rules_on_total_qty(invoice, profile, order_type, customer, price_list, mode):
	"""Áp Pricing Rule theo TỔNG qty của mỗi item_code trong hóa đơn.

	ERPNext xét qty của luật theo TỪNG DÒNG; cùng món tách dòng (khác tùy chọn) như 2+2 ly
	sẽ chỉ được mức giảm của qty 2. Cách làm: với mã có >= 2 dòng (không tính dòng tặng),
	dựng hóa đơn tạm trong bộ nhớ, mỗi mã một dòng qty = tổng, để ERPNext tự chọn luật,
	rồi chép kết quả sang mọi dòng thật cùng mã. Luật vẫn tính theo từng mã (không cộng chéo).

	KHÔNG dùng Pricing Rule.is_cumulative (cộng qty qua các hóa đơn trước) hay mixed_conditions
	(cộng chéo giữa các mã). Luật tặng sản phẩm (Product) không gộp: giữ theo từng dòng.
	"""
	from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules

	by_code = {}
	for row in invoice.items:
		if not cint(row.get("is_free_item")):
			by_code.setdefault(row.item_code, []).append(row)
	multi = {code: rows for code, rows in by_code.items() if len(rows) > 1}
	if not multi:
		return

	temp = _new_invoice_header(profile, order_type, customer, price_list, mode)
	for code, rows in multi.items():
		first = rows[0]
		temp.append(
			"items",
			{
				"item_code": code,
				"item_name": first.item_name,
				"qty": sum(flt(r.qty) for r in rows),
				"uom": first.uom,
				"stock_uom": first.stock_uom,
				"conversion_factor": first.conversion_factor or 1,
			},
		)
	temp.set_missing_values()

	for t in temp.items:
		if cint(t.get("is_free_item")) or t.item_code not in multi:
			continue
		rules = get_applied_pricing_rules(t.get("pricing_rules"))
		kinds = {
			frappe.db.get_value("Pricing Rule", r, "price_or_product_discount") for r in rules
		}
		if "Product" in kinds:
			frappe.log_error(
				title="MYPOS: CTKM tặng sản phẩm không gộp qty",
				message=f"{t.item_code}: luật {rules} là tặng sản phẩm, giữ áp theo từng dòng.",
			)
			continue
		for row in multi[t.item_code]:
			if rules:
				for field in _RULE_FIELDS:
					row.set(field, t.get(field))
			else:
				row.pricing_rules = ""
				row.discount_percentage = 0
				row.discount_amount = 0
				row.rate = flt(row.price_list_rate)


def reapply_total_qty_rules(doc):
	"""doc_events POS Invoice `validate` (chạy SAU validate của ERPNext): giữ CTKM theo TỔNG qty mỗi mã khi LƯU đơn.

	ERPNext 16.61 (`pricing_rule.select_pricing_rules`) chỉ dùng lại luật đã ghi trên dòng khi SUBMIT và dòng không đổi
	(`is_row_unchanged_since_save`); mọi lần lưu khác (insert ở create_draft_order, save trong pay_cash / webhook SePay,
	sửa trên Desk) chọn lại luật theo qty TỪNG dòng -> 2 + 2 ly cùng mã chỉ được mức của qty 2. Hàm này áp lại kết quả
	`_apply_rules_on_total_qty` (cùng logic với preview) rồi tính lại tổng. Lúc submit ERPNext dùng lại luật đã lưu.

	Chỉ chạy khi: không phải đơn trả hàng, không bật ignore_pricing_rule, chưa hủy, có >= 2 dòng (không tính dòng tặng)
	cùng mã. Kiểm thanh toán đủ (`validate_full_payment`) chỉ chạy lúc submit nên không bị tổng tạm của ERPNext chặn.
	"""
	if doc.get("is_return") or cint(doc.get("ignore_pricing_rule")) or cint(doc.docstatus) == 2:
		return
	codes = [r.item_code for r in doc.get("items") or [] if r.item_code and not cint(r.get("is_free_item"))]
	if len(codes) == len(set(codes)) or not doc.get("pos_profile"):
		return

	profile = frappe.get_cached_doc("POS Profile", doc.pos_profile)
	pay = next((p for p in doc.get("payments") or [] if p.mode_of_payment), None)
	if not pay:
		pay = next((p for p in profile.get("payments") or [] if p.mode_of_payment), None)
	if not pay:
		return
	mode = {
		"name": pay.mode_of_payment,
		"account": pay.get("account") or "",
		"type": pay.get("type") or frappe.db.get_value("Mode of Payment", pay.mode_of_payment, "type"),
	}

	before = [(flt(r.rate), r.get("pricing_rules")) for r in doc.items]
	_apply_rules_on_total_qty(
		doc, profile, doc.get("order_type"), doc.customer, doc.get("selling_price_list"), mode
	)
	if before == [(flt(r.rate), r.get("pricing_rules")) for r in doc.items]:
		return
	doc.calculate_taxes_and_totals()
	if hasattr(doc, "set_pos_paid_amount"):
		doc.set_pos_paid_amount()
	if hasattr(doc, "validate_change_amount"):
		doc.validate_change_amount()


# ---------------------------------------------------------------------------
# Màn Đơn hàng (Orders): "Ca hiện tại" (mặc định) và "Lịch sử" (chỉ MANAGER)
# ---------------------------------------------------------------------------
# POS Invoice không có link tới POS Opening Entry. ERPNext chỉ cho mỗi POS Profile 1 ca Open
# (sales_invoice.validate_pos_opening_entry) và đóng ca gom đơn theo
# Timestamp(posting_date, posting_time) >= period_start_date (pos_closing_entry.build_invoice_query)
# -> đơn thuộc ca hiện tại = cùng POS Profile + Timestamp >= period_start_date của ca Open.
ORDERS_MAX_LIMIT = 200
HISTORY_MAX_DAYS = 31
HISTORY_STATUSES = ("Paid", "Credit Note Issued", "Consolidated")
ORDER_SCOPES = ("shift", "history")
ORDER_LIST_FIELDS = (
	"name",
	"customer",
	"customer_name",
	"order_type",
	"order_channel",
	"status",
	"docstatus",
	"grand_total",
	"rounded_total",
	"currency",
	"payment_status",
	"payment_code",
	"custom_kitchen_status",
	"buzzer",
	"creation",
	"pos_profile",
	# Trả hàng (2026-12-05, docs/rules/returns.md): "" / Đã trả một phần / Đã trả toàn bộ + tổng tiền đã hoàn.
	"custom_return_state",
	"custom_returned_amount",
	# Chứng từ trả (tab "Đã trả"): đơn gốc, người / giờ trả, đã in phiếu chưa.
	"return_against",
	"custom_return_by",
	"custom_return_at",
	"custom_receipt_printed",
)


def _order_scope(scope, roles=None):
	"""Kiểm tra scope; "history" chỉ dành cho MANAGER (gồm System Manager / Administrator)."""
	scope = scope or "shift"
	if scope not in ORDER_SCOPES:
		frappe.throw(_("Chế độ xem đơn không hợp lệ."))
	if scope == "history" and not (roles or _pos_roles())["manager"]:
		frappe.throw(_("Chỉ quản lý (POS MANAGER) được xem lịch sử đơn."), frappe.PermissionError)
	return scope


def _open_shift_of(profile_name):
	"""Ca POS đang mở của POS Profile (bất kỳ thu ngân), không có -> None. Không tự mở ca."""
	rows = frappe.get_all(
		"POS Opening Entry",
		filters={"pos_profile": profile_name, "status": "Open", "docstatus": 1},
		fields=["name", "period_start_date"],
		order_by="period_start_date desc",
		limit=1,
	)
	return rows[0] if rows else None


def _history_range(from_date=None, to_date=None):
	"""[from, to] của Lịch sử: mặc định hôm qua; from <= to; tối đa HISTORY_MAX_DAYS ngày."""
	yesterday = add_days(nowdate(), -1)
	try:
		start = getdate(from_date or yesterday)
		end = getdate(to_date or from_date or yesterday)
	except Exception:
		frappe.throw(_("Ngày lọc không hợp lệ."))
	if start > end:
		frappe.throw(_("Ngày bắt đầu phải trước hoặc bằng ngày kết thúc."))
	if (end - start).days + 1 > HISTORY_MAX_DAYS:
		frappe.throw(_("Chỉ xem được tối đa {0} ngày mỗi lần.").format(HISTORY_MAX_DAYS))
	return start, end


def _like(text):
	"""Mẫu LIKE chứa `text` (thoát ký tự đặc biệt)."""
	text = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
	return f"%{text}%"


def _order_conditions(invoice, profile_name, scope, status, shift, from_date=None, to_date=None, search=None):
	"""Điều kiện frappe.qb cho danh sách đơn Orders. None = chắc chắn rỗng (ca hiện tại khi chưa mở ca)."""
	from frappe.query_builder import functions as fn

	# Tab "Đã trả" (0.5.0): CHỈ chứng từ trả (is_return = 1, đã submit); mọi tab khác CHỈ đơn bán (is_return = 0).
	returned = status == "returned"
	cond = (invoice.pos_profile == profile_name) & (invoice.is_return == (1 if returned else 0))
	if scope == "history":
		start, end = _history_range(from_date, to_date)
		cond &= (invoice.docstatus == 1) & invoice.posting_date.between(start, end)
		if not returned:
			cond &= invoice.status.isin(HISTORY_STATUSES)
	else:
		if not shift:
			return None
		cond &= fn.Timestamp(invoice.posting_date, invoice.posting_time) >= shift.period_start_date
		draft = invoice.docstatus == 0
		# Đã thanh toán = Paid, hoặc Credit Note Issued (đã trả một phần / toàn bộ, chưa gộp).
		paid = (invoice.docstatus == 1) & invoice.status.isin(SOLD_STATUSES)
		if returned:
			cond &= invoice.docstatus == 1
		elif status == "draft":
			cond &= draft
		elif status == "paid":
			cond &= paid
		else:
			cond &= draft | paid

	query = (search or "").strip().lstrip("#").strip()[:100]
	if query:
		pattern = _like(query)
		cond &= invoice.name.like(pattern) | invoice.customer_name.like(pattern)
	return cond


def _set_return_by_names(rows):
	"""Tên người trả (User.full_name) cho dòng chứng từ trả — MỘT truy vấn."""
	users = {r.get("custom_return_by") for r in rows if r.get("custom_return_by")}
	names = dict(frappe.get_all("User", filters={"name": ["in", list(users)]}, fields=["name", "full_name"], as_list=True)) if users else {}
	for r in rows:
		if r.get("custom_return_by"):
			r["return_by_name"] = names.get(r["custom_return_by"]) or r["custom_return_by"]


def _count(invoice, cond):
	from frappe.query_builder.functions import Count

	if cond is None:
		return 0
	return cint(frappe.qb.from_(invoice).select(Count("*")).where(cond).run()[0][0])


@frappe.whitelist()
def get_orders(status="all", limit=50, scope="shift", from_date=None, to_date=None, search=None, start=0):
	"""Danh sách đơn cho màn hình Orders (của POS Profile hiện tại).

	status: "all" | "draft" | "paid" | "returned" (chứng từ trả — tab "Đã trả", 0.5.0; cả 2 scope).
	scope:
	- "shift" (mặc định): đơn Draft + Paid của ca đang mở; chưa mở ca -> [].
	- "history" (chỉ MANAGER): đơn Paid + Consolidated có posting_date trong [from_date, to_date]
	  (mặc định hôm qua, tối đa HISTORY_MAX_DAYS ngày); `status` chỉ xét "returned" (chứng từ trả), còn lại = đơn bán.
	Dòng chứng từ trả có thêm return_against, custom_return_by (+ return_by_name), custom_return_at, custom_receipt_printed.
	search: khớp mã đơn / tên khách. limit <= ORDERS_MAX_LIMIT, start = vị trí bắt đầu ("Xem thêm").
	Mỗi dòng giữ nguyên khóa cũ (+ amount, buzzer_number).
	"""
	from frappe.query_builder import DocType, Order

	_require_sale_role()
	scope = _order_scope(scope)
	profile_name = resolve_pos_profile_name()
	shift = _open_shift_of(profile_name) if scope == "shift" else None

	invoice = DocType("POS Invoice")
	cond = _order_conditions(invoice, profile_name, scope, status, shift, from_date, to_date, search)
	if cond is None:
		return []

	limit = min(max(cint(limit) or 50, 1), ORDERS_MAX_LIMIT)
	orders = (
		frappe.qb.from_(invoice)
		.select(*[invoice[f] for f in ORDER_LIST_FIELDS])
		.where(cond)
		.orderby(invoice.creation, order=Order.desc)
		.orderby(invoice.name, order=Order.desc)
		.limit(limit)
		.offset(max(cint(start), 0))
		.run(as_dict=True)
	)

	for order in orders:
		order["amount"] = flt(order.get("rounded_total") or order.get("grand_total"))
	_set_return_by_names(orders)
	_set_buzzer_numbers(orders)
	# is_walk_in: khách vãng lai theo POS Profile của chính đơn (frontend không so tên Customer).
	mark_walk_in(orders)

	return orders


@frappe.whitelist()
def get_orders_shift(limit=200):
	"""Orders, Ca hiện tại: 2 danh sách + bộ đếm trong MỘT request (2026-11-25, thay 3 request song song).

	Trả {drafts, paid, returns, summary} — đúng kết quả get_orders(status="draft"/"paid"/"returned") + get_orders_summary(scope="shift").
	`returns` (0.5.0): chứng từ trả của ca (tab "Đã trả"), đi cùng request poll -> số đếm tab cập nhật như các tab khác.
	"""
	_require_sale_role()
	return {
		"drafts": get_orders(status="draft", limit=limit),
		"paid": get_orders(status="paid", limit=limit),
		"returns": get_orders(status="returned", limit=limit),
		"summary": get_orders_summary(scope="shift"),
	}


@frappe.whitelist()
def get_pos_changes():
	"""Phiên bản thay đổi của POS Profile người gọi — CHỈ đọc Redis (+ cache POS Profile của user), không truy vấn đơn.

	Màn Pha chế / Orders / hàng chờ thu ngân / chọn thẻ bàn poll hàm này và chỉ tải lại danh sách khi `v` đổi
	(change_feed.py, `docs/rules/realtime.md`). Trả {profile, v}.
	"""
	from ..doctype.pos_invoice_hooks.change_feed import cached_profile_of_user, get_version

	_require_pos_role(_pos_roles())
	profile = cached_profile_of_user(resolve_pos_profile_name)
	return {"profile": profile, "v": get_version(profile)}


@frappe.whitelist()
def get_stock_availability():
	"""Tồn khả dụng của các món trong menu, theo KHO của POS Profile người gọi (2026-11-29, docs/rules/stock.md).

	Trả {profile, v, warehouse, items: {item_code: {kind, qty, enforce, short}}}. Tính một lần cho cả menu, cache Redis
	CACHE_SECONDS theo (kho, Price List, phiên bản thay đổi) -> đơn mới / thanh toán / hủy / nhập xuất kho đổi khóa ngay.
	Món không quản lý tồn và không có Product Bundle: không có trong `items` (frontend không hiện số).
	"""
	from ..doctype.mypos_menu.mypos_menu import MYPOSMenu
	from ..doctype.pos_invoice_hooks.change_feed import get_version

	_require_sale_role()
	profile = _get_pos_profile()
	version = get_version(profile.name)
	warehouse = profile.get("warehouse") or ""
	price_list = profile.get("selling_price_list") or ""
	if not warehouse or not price_list:
		return {"profile": profile.name, "v": version, "warehouse": warehouse, "items": {}}
	codes = MYPOSMenu.menu_item_codes(price_list)
	items = cached_snapshot(codes, warehouse, f"{price_list}:{version}")
	return {"profile": profile.name, "v": version, "warehouse": warehouse, "items": items}


@frappe.whitelist()
def get_orders_summary(scope="shift", from_date=None, to_date=None, search=None):
	"""Bộ đếm + thông tin ca cho màn Orders (COUNT cùng bộ lọc với get_orders).

	Trả {scope, shift: {name, period_start_date} | None, counts: {draft, paid, returned}, old_drafts,
	from_date, to_date}. old_drafts = đơn Draft của POS Profile thuộc ca trước (trước giờ mở ca
	hiện tại, hoặc mọi Draft khi chưa mở ca) — chỉ tính cho MANAGER, role khác = 0.
	"""
	from frappe.query_builder import DocType
	from frappe.query_builder import functions as fn

	_require_sale_role()
	roles = _pos_roles()
	scope = _order_scope(scope, roles)
	profile_name = resolve_pos_profile_name()
	shift = _open_shift_of(profile_name)
	invoice = DocType("POS Invoice")

	def count(status):
		return _count(
			invoice,
			_order_conditions(invoice, profile_name, scope, status, shift, from_date, to_date, search),
		)

	result = {
		"scope": scope,
		"shift": {"name": shift.name, "period_start_date": str(shift.period_start_date)} if shift else None,
		"from_date": None,
		"to_date": None,
	}
	if scope == "history":
		start, end = _history_range(from_date, to_date)
		result.update(from_date=str(start), to_date=str(end))
		result["counts"] = {"draft": 0, "paid": count("paid"), "returned": count("returned")}
	else:
		result["counts"] = {"draft": count("draft"), "paid": count("paid"), "returned": count("returned")}

	old_drafts = 0
	if roles["manager"]:
		cond = (invoice.pos_profile == profile_name) & (invoice.docstatus == 0) & (invoice.is_return == 0)
		if shift:
			cond &= fn.Timestamp(invoice.posting_date, invoice.posting_time) < shift.period_start_date
		old_drafts = _count(invoice, cond)
	result["old_drafts"] = old_drafts
	return result


@frappe.whitelist()
def get_order_detail(invoice_name):
	"""Chi tiết một đơn (món, tổng tiền, thanh toán, trạng thái bếp, thẻ bàn, CTKM)."""
	from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules

	from ..doctype.mypos_option_group.option_resolver import read_line_options

	from ..doctype.pos_invoice_hooks import order_return as R

	invoice = frappe.get_doc("POS Invoice", invoice_name)
	sizes = _size_labels([row.item_code for row in invoice.items])
	returned = R.returned_qty_map([invoice.name]) if not cint(invoice.get("is_return")) else {}

	items = [
		{
			"row": row.name,
			# Số lượng đã trả của dòng (chứng từ trả đã submit, 2026-12-05); qty giữ số đã bán.
			"returned_qty": flt(returned.get(row.name)),
			"item_code": row.item_code,
			"item_name": row.item_name,
			"qty": flt(row.qty),
			"rate": flt(row.rate),
			"amount": flt(row.amount),
			"sugar_level": row.get("sugar_level") or "",
			"ice_level": row.get("ice_level") or "",
			"options": read_line_options(row.get("options"), row.get("sugar_level"), row.get("ice_level")),
			"size": sizes.get(row.item_code, ""),
			"price_list_rate": flt(row.price_list_rate),
			"discount_percentage": flt(row.discount_percentage),
			"pricing_rules": get_applied_pricing_rules(row.get("pricing_rules")),
			"send_to_kitchen": 0 if row.get("custom_send_to_kitchen") == 0 else 1,
			"is_free_item": cint(row.get("is_free_item")),
		}
		for row in invoice.items
	]
	_apply_gift_names(items)

	payments = [
		{
			"mode_of_payment": row.mode_of_payment,
			"amount": flt(row.amount),
			"type": row.type,
			"account": row.account,
		}
		for row in invoice.payments
	]

	# Trả hàng (2026-12-05): các chứng từ trả + khả năng trả (tính cho thu ngân / quản lý — role được trả, return_api._require_return_role).
	returns = [
		{
			"name": r.name,
			"amount": -flt(r.rounded_total or r.grand_total),
			"reason": r.custom_return_reason or "",
			"by": r.custom_return_by or "",
			"at": str(r.custom_return_at or r.creation),
			"printed": cint(r.get("custom_receipt_printed")),
		}
		for r in (R.returns_of(invoice.name) if not cint(invoice.get("is_return")) else [])
	]
	can_return, return_block_reason = False, ""
	roles = _pos_roles()
	if (roles["manager"] or roles["cashier"]) and invoice.docstatus == 1 and not cint(invoice.get("is_return")):
		info = R.analyze(invoice)
		can_return = info["mode"] != R.MODE_BLOCKED
		return_block_reason = "" if can_return else info["reason"]

	return {
		"name": invoice.name,
		"customer": invoice.customer,
		"customer_name": invoice.customer_name or invoice.customer,
		"is_walk_in": is_walk_in(invoice.pos_profile, invoice.customer),
		"is_return": cint(invoice.get("is_return")),
		"return_against": invoice.get("return_against") or "",
		# Chỉ có ở chứng từ trả (in phiếu trả hàng, chi tiết tab "Đã trả").
		"return_reason": invoice.get("custom_return_reason") or "",
		"return_by": invoice.get("custom_return_by") or "",
		"return_by_name": (frappe.db.get_value("User", invoice.get("custom_return_by"), "full_name")
			if invoice.get("custom_return_by") else "") or invoice.get("custom_return_by") or "",
		"return_at": str(invoice.get("custom_return_at") or ""),
		"receipt_printed": cint(invoice.get("custom_receipt_printed")),
		"receipt_printed_at": str(invoice.get("custom_receipt_printed_at") or ""),
		"return_state": invoice.get("custom_return_state") or "",
		"returned_amount": flt(invoice.get("custom_returned_amount")),
		"returns": returns,
		"can_return": can_return,
		"return_block_reason": return_block_reason,
		"order_type": invoice.order_type,
		"order_channel": invoice.order_channel,
		"status": invoice.status,
		"docstatus": invoice.docstatus,
		"payment_status": invoice.payment_status,
		"payment_code": invoice.payment_code or "",
		"custom_kitchen_status": invoice.custom_kitchen_status or "",
		# Người/giờ từng bước + kết thúc có lý do (2026-11-20, kitchen_status.py).
		"kitchen_done_by": invoice.get("kitchen_done_by") or "",
		"kitchen_done_at": invoice.get("kitchen_done_at"),
		"kitchen_completed_by": invoice.get("kitchen_completed_by") or "",
		"kitchen_completed_at": invoice.get("kitchen_completed_at"),
		"kitchen_outcome_reason": invoice.get("kitchen_outcome_reason") or "",
		"cancel_reason": invoice.get("custom_cancel_reason") or "",
		"buzzer": invoice.buzzer,
		"buzzer_number": _buzzer_number(invoice.buzzer),
		"grand_total": flt(invoice.grand_total),
		"amount": flt(invoice.rounded_total or invoice.grand_total),
		"currency": invoice.currency,
		"items": items,
		"payments": payments,
		"creation": invoice.creation,
		"order_note": invoice.get("order_note") or "",
		"discount_amount": flt(invoice.discount_amount),
		"redeemed_points": int(flt(invoice.get("redeemed_points"))),
		# Tách discount_amount (2026-12-05): giảm theo luật hóa đơn + đổi điểm.
		"transaction_discount": discount_parts(invoice)[0],
		"loyalty_discount": discount_parts(invoice)[1],
		"transaction_discount_label": discount_parts(invoice)[2],
		# Phụ thu tùy chọn món đã lưu trên hóa đơn (dòng Taxes and Charges kiểu Actual).
		"total_surcharge": flt(sum(flt(t.tax_amount) for t in invoice.get("taxes") or [] if _is_surcharge_row(t))),
	}


@frappe.whitelist()
def pay_cash(invoice_name):
	"""Thu tiền tại quầy: đặt 1 dòng thanh toán = mode tiền mặt (Cash) của POS Profile của đơn, đúng số tiền, rồi submit.

	Mode lấy theo POS Profile (2026-11-28), không giữ mode gán lúc tạo đơn (đơn cũ có thể mang mode ngoài profile).
	Profile không có mode loại Cash -> lỗi rõ."""
	_require_sale_role()
	invoice = frappe.get_doc("POS Invoice", invoice_name)

	if invoice.docstatus != 0:
		frappe.throw(_("Đơn {0} không ở trạng thái Draft.").format(invoice_name))

	if not invoice.pos_profile:
		frappe.throw(_("Đơn {0} không có POS Profile.").format(invoice_name))

	amount = flt(invoice.rounded_total or invoice.grand_total)

	# Tồn bị trừ ngoài POS sau khi đơn giữ chỗ -> ERPNext sẽ từ chối submit (thông báo tiếng Anh). Báo trước bằng tiếng Việt.
	from ..doctype.pos_invoice_hooks.stock_availability import submit_shortfall

	missing = submit_shortfall(invoice)
	if missing:
		frappe.throw(
			_("Không đủ hàng để thanh toán đơn {0} (thiếu: {1}). Nhờ quản lý kiểm tra kho hoặc hủy đơn.").format(
				invoice_name, ", ".join(missing)
			),
			title=_("Không đủ hàng"),
		)

	set_invoice_payment_mode(invoice, frappe.get_doc("POS Profile", invoice.pos_profile), "Cash")
	for payment in invoice.payments:
		payment.amount = amount

	invoice.save(ignore_permissions=True)
	invoice.submit()
	invoice.reload()

	return {
		"invoice_name": invoice.name,
		"status": invoice.status,
		"payment_status": invoice.payment_status,
		"amount": amount,
		"currency": invoice.currency,
	}

@frappe.whitelist()
def cancel_draft_order(invoice_name, force=0, reason=None, note=None):
	"""Hủy đơn Draft chưa thanh toán: đơn chuyển Cancelled, lý do lưu ở custom_cancel_reason (order_cancel.cancel_draft).

	Dùng chung cho màn Orders (/pos) và nút "Hủy đơn" trên form POS Invoice (Desk, quản lý).
	- Chỉ cho docstatus = 0. Đơn đã thanh toán không hủy được tại POS.
	- Đơn đã sinh QR (đang chờ chuyển khoản) cần force=1 để tránh hủy nhầm
	  đơn khách đã chuyển tiền.
	- Thẻ bàn tự được nhả vì _assign_buzzer / get_buzzers chỉ xét đơn docstatus 0/1.
	- reason: phải thuộc order_cancel.MANUAL_REASONS, "Khác" bắt buộc note.
	  reason=None (giao diện cũ chưa gửi) -> vẫn hủy, lý do REASON_LEGACY.
	"""
	from ..doctype.pos_invoice_hooks import order_cancel as OC

	_require_sale_role()
	if reason is None:
		reason = OC.REASON_LEGACY
	else:
		reason = str(reason).strip()
		if reason not in OC.MANUAL_REASONS:
			frappe.throw(_("Chọn lý do hủy đơn: {0}.").format(", ".join(OC.MANUAL_REASONS)))
		if reason == OC.REASON_OTHER and not (note or "").strip():
			frappe.throw(_("Lý do \"Khác\": nhập ghi chú."))
	invoice = frappe.get_doc("POS Invoice", invoice_name)

	if invoice.docstatus != 0:
		frappe.throw(_("Đơn {0} đã thanh toán, không thể hủy tại POS.").format(invoice_name))

	if (invoice.get("payment_status") or "") == "Đang chờ" and not int(force or 0):
		frappe.throw(
			_(
				"Đơn {0} đã sinh mã QR và đang chờ thanh toán. "
				"Hãy chắc chắn khách chưa chuyển tiền trước khi hủy."
			).format(invoice_name)
		)

	buzzer_number = _buzzer_number(invoice.buzzer)
	result = OC.cancel_draft(invoice_name, reason, OC.SOURCE_MANUAL, note=note)

	return {
		"invoice_name": invoice_name,
		"buzzer_number": buzzer_number,
		"cancel_reason": result["cancel_reason"],
		"message": _("Đã hủy đơn {0}.").format(invoice_name),
	}


@frappe.whitelist()
def generate_qr(invoice_name):
	"""Sinh mã VietQR cho đơn (idempotent — gọi lại trả về mã cũ)."""
	from ..doctype.sepay.sepay import generate_qr_for_invoice

	from .customer_display_api import touch_order

	result = generate_qr_for_invoice(invoice_name)
	# Màn khách hiện mã QR của đơn (sau commit; lỗi không chặn sinh QR).
	if result and result.get("qr_url"):
		touch_order(invoice_name, frappe.db.get_value("POS Invoice", invoice_name, "pos_profile"), qr=result)
	return result


# 2026-11-23: bỏ API confirm_pickup (nhả thẻ thủ công). Thẻ tự nhả khi đơn kết thúc / bị hủy (pos_invoice_hooks).


SERVE_QUEUE_LIMIT = 50
SERVE_PREVIEW_ITEMS = 2


@frappe.whitelist()
def get_serve_queue():
	"""Hàng chờ phục vụ cho thu ngân (2026-11-23): đơn tại quầy (kênh khác QR) đã thanh toán, pha chế "Đã làm",
	của POS Profile hiện tại — đơn cũ nhất trước.

	Dine In: phục vụ mang tới thẻ bàn; Take Away: gọi khách lấy. Đơn QR không vào (khách tự tới quầy, luồng QR không đổi).
	Chặn KITCHEN (_require_sale_role). Không gửi chéo chi nhánh: lọc theo resolve_pos_profile_name() của người gọi.
	Mỗi đơn: name, order_type, buzzer_number, customer_name ("" nếu khách vãng lai của POS Profile), is_walk_in,
	item_count, items_preview,
	done_at, waiting_seconds (tính ở server, không phụ thuộc đồng hồ máy quầy).
	"""
	from frappe.utils import get_datetime, time_diff_in_seconds

	from ..doctype.pos_invoice_hooks.kitchen_status import KS_PREPARED

	_require_sale_role()
	profile_name = resolve_pos_profile_name()
	rows = frappe.get_all(
		"POS Invoice",
		filters={
			"pos_profile": profile_name,
			"docstatus": 1,
			"status": ["in", SOLD_STATUSES],
			"is_return": 0,
			"custom_kitchen_status": KS_PREPARED,
			"order_channel": ["!=", "QR"],
		},
		fields=["name", "order_type", "customer", "customer_name", "buzzer", "kitchen_done_at", "creation"],
		order_by="creation asc",
		limit=SERVE_QUEUE_LIMIT,
	)
	if not rows:
		return []

	from ..doctype.pos_invoice_hooks.order_return import net_items

	names = [r.name for r in rows]
	items = {}
	# Số lượng còn lại sau trả hàng (net_items bỏ dòng đã trả hết).
	for it in net_items(names, frappe.get_all(
		"POS Invoice Item",
		filters={"parent": ["in", names], "parenttype": "POS Invoice"},
		fields=["parent", "name", "item_name", "qty"],
		order_by="parent asc, idx asc",
	)):
		items.setdefault(it.parent, []).append(it)

	buzzers = {r.buzzer for r in rows if r.buzzer}
	numbers = dict(frappe.get_all("MYPOS Buzzer", filters={"name": ["in", list(buzzers)]},
		fields=["name", "buzzer_number"], as_list=True)) if buzzers else {}

	now = now_datetime()
	walk_in = get_walk_in_customer(profile_name)
	result = []
	for r in rows:
		lines = items.get(r.name, [])
		done_at = r.kitchen_done_at or r.creation
		walk = bool(walk_in) and r.customer == walk_in
		result.append({
			"name": r.name,
			"order_type": r.order_type,
			"buzzer_number": numbers.get(r.buzzer) if r.buzzer else None,
			"customer_name": "" if walk else (r.customer_name or r.customer or ""),
			"is_walk_in": walk,
			"item_count": int(sum(flt(x.qty) for x in lines)),
			"items_preview": [f"{x.item_name} x{int(flt(x.qty))}" for x in lines[:SERVE_PREVIEW_ITEMS]],
			"more_lines": max(len(lines) - SERVE_PREVIEW_ITEMS, 0),
			"done_at": str(done_at) if done_at else None,
			"waiting_seconds": max(int(time_diff_in_seconds(now, get_datetime(done_at))), 0) if done_at else 0,
		})
	# Cũ nhất (theo giờ "Đã làm") trước.
	result.sort(key=lambda o: -o["waiting_seconds"])
	return result


@frappe.whitelist()
def get_status_board():
	"""Bảng trạng thái bếp (đơn đã thanh toán, đang làm / hoàn thành)."""
	from ..doctype.pos_invoice_hooks.pos_invoice_hooks import get_status_board_orders

	return get_status_board_orders()

@frappe.whitelist()
def get_kitchen_orders(status=None, limit=100):
	"""Đơn đã thanh toán cho màn pha chế, đơn cũ nhất lên đầu.

	Chỉ trả trạng thái nằm trong KITCHEN_TABS_BY_ROLE của user. "Đã hoàn thành" chỉ lấy
	đơn posting_date = hôm nay (Chưa làm / Đã làm lấy mọi ngày).
	Chỉ đơn của POS Profile user thuộc về (2026-11-25, D1; trước đó lấy mọi chi nhánh). User không phải quản lý mà không
	thuộc Applicable for Users của profile đang bật nào -> lỗi rõ ràng (NO_PROFILE_MEMBERSHIP_MSG).
	"""
	roles = _pos_roles()
	_require_pos_role(roles)
	allowed = _kitchen_tabs(roles)
	profile_name = resolve_pos_profile_name(require_membership=not roles["manager"])

	if status:
		if status not in KITCHEN_FLOW:
			frappe.throw(_("Trạng thái không hợp lệ."))
		if status not in allowed:
			frappe.throw(
				_("Bạn không có quyền xem đơn ở trạng thái '{0}'.").format(status),
				frappe.PermissionError,
			)
		statuses = [status]
	else:
		statuses = allowed

	if not statuses:
		return []

	fields = ["name", "customer", "customer_name", "order_type", "order_channel",
		"custom_kitchen_status", "buzzer", "order_note", "creation", "modified", "pos_profile"]
	base = {"docstatus": 1, "status": ["in", SOLD_STATUSES], "pos_profile": profile_name}
	cap = min(int(limit), 200)

	orders = []
	open_statuses = [s for s in statuses if s != "Đã hoàn thành"]
	if open_statuses:
		orders += frappe.get_all(
			"POS Invoice",
			filters={**base, "custom_kitchen_status": ["in", open_statuses]},
			fields=fields,
			order_by="creation asc",
			limit=cap,
		)
	if "Đã hoàn thành" in statuses:
		orders += frappe.get_all(
			"POS Invoice",
			filters={**base, "custom_kitchen_status": "Đã hoàn thành", "posting_date": nowdate()},
			fields=fields,
			order_by="creation asc",
			limit=cap,
		)
	if not orders:
		return []
	orders.sort(key=lambda o: o.creation)

	from ..doctype.pos_invoice_hooks.order_return import net_items

	names = [o.name for o in orders]
	# Món đã trả (đơn trả một phần, 2026-12-05) không còn hiện / không được làm: số lượng còn lại, bỏ dòng đã trả hết.
	rows = net_items(names, frappe.get_all(
		"POS Invoice Item",
		filters={"parent": ["in", names], "parenttype": "POS Invoice"},
		fields=["parent", "name", "idx", "item_code", "item_name", "qty",
			"sugar_level", "ice_level", "options", "is_free_item"]
		+ (["custom_send_to_kitchen"] if frappe.get_meta("POS Invoice Item").has_field("custom_send_to_kitchen") else []),
		order_by="parent asc, idx asc",
	))
	from ..doctype.mypos_option_group.option_resolver import read_line_options

	by_parent = {}
	for r in rows:
		by_parent.setdefault(r.parent, []).append({
			"item_code": r.item_code,
			"item_name": r.item_name,
			"qty": flt(r.qty),
			"sugar_level": r.sugar_level or "",
			"ice_level": r.ice_level or "",
			"options": read_line_options(r.get("options"), r.sugar_level, r.ice_level),
			# Cờ "Gửi pha chế" (2026-11-29): 0 = món lấy tại quầy, màn Pha chế chỉ ghi chú, không in tem.
			"send_to_kitchen": 0 if r.get("custom_send_to_kitchen") == 0 else 1,
			"is_free_item": cint(r.is_free_item),
		})
	_apply_gift_names([ln for lines in by_parent.values() for ln in lines])

	# Pha chế thuần (KITCHEN, không phải thu ngân / quản lý): ẩn đơn không có món nào cần pha chế.
	if roles["kitchen"] and not roles["cashier"] and not roles["manager"]:
		orders = [o for o in orders if any(i["send_to_kitchen"] for i in by_parent.get(o.name, []))]

	for o in orders:
		o["kitchen_status"] = o.pop("custom_kitchen_status")
		o["items"] = by_parent.get(o.name, [])
		o["customer_name"] = o.get("customer_name") or o.get("customer")
	_set_buzzer_numbers(orders)
	mark_walk_in(orders)
	return orders


@frappe.whitelist()
def set_kitchen_status(invoice_name, status):
	"""Đổi trạng thái pha chế, chỉ cho đi tiến từng bước, đúng bước role được phép."""
	roles = _pos_roles()
	_require_pos_role(roles)
	if status not in KITCHEN_FLOW:
		frappe.throw(_("Trạng thái không hợp lệ."))

	from ..doctype.pos_invoice_hooks import order_return as R

	# Khóa dòng đơn trước khi đọc (2026-12-05): không chạy chồng với trả đơn (return_api), bên nào khóa trước thắng.
	R.lock_invoice(invoice_name)
	invoice = frappe.get_doc("POS Invoice", invoice_name)
	if invoice.docstatus != 1 or cint(invoice.get("is_return")) or invoice.status not in SOLD_STATUSES:
		frappe.throw(_("Đơn {0} chưa thanh toán.").format(invoice_name))

	current = invoice.custom_kitchen_status or "Chưa làm"
	if current not in KITCHEN_FLOW or (current == KITCHEN_FLOW[-1] and current != status):
		frappe.throw(_("Đơn {0} đã kết thúc ({1}), không đổi trạng thái pha chế được.").format(invoice_name, current))
	if KITCHEN_FLOW.index(status) != KITCHEN_FLOW.index(current) + 1:
		frappe.throw(
			_("Không thể chuyển {0} từ '{1}' sang '{2}'.").format(invoice_name, current, status)
		)

	if (current, status) not in _kitchen_transitions(roles):
		frappe.throw(
			_("Vai trò của bạn không được chuyển đơn từ '{0}' sang '{1}'.").format(current, status),
			frappe.PermissionError,
		)
	if status == KITCHEN_FLOW[1] and not R.kitchen_lines_left(invoice):
		frappe.throw(_("Đơn {0} đã trả các món pha chế, không pha chế nữa.").format(invoice_name))

	invoice.custom_kitchen_status = status
	# Người/giờ từng bước (2026-11-20).
	if status == KITCHEN_FLOW[1]:
		invoice.kitchen_done_by = frappe.session.user
		invoice.kitchen_done_at = now_datetime()
	elif status == KITCHEN_FLOW[-1]:
		invoice.kitchen_completed_by = frappe.session.user
		invoice.kitchen_completed_at = now_datetime()
	invoice.save(ignore_permissions=True)  # hook on_update_after_submit tự nhả thẻ bàn
	return {"invoice_name": invoice.name, "kitchen_status": status}


def _resolve_consolidated(invoice, outcome, text):
	"""Đơn đã gộp khi đóng ca (Consolidated) mà còn Chưa làm / Đã làm (dữ liệu cũ): quản lý kết thúc bằng db_set —
	không save() lại hóa đơn đã gộp. Thẻ bàn: nhả nếu không còn đơn khác giữ."""
	from ..doctype.pos_invoice_hooks import kitchen_status as KS

	if not _pos_roles()["manager"]:
		frappe.throw(_("Đơn {0} đã gộp khi đóng ca: chỉ quản lý (POS MANAGER) được xử lý.").format(invoice.name), frappe.PermissionError)
	previous = invoice.custom_kitchen_status or KS.KS_TODO
	actor = frappe.session.user
	invoice.db_set(
		{
			"custom_kitchen_status": outcome,
			"kitchen_completed_by": actor,
			"kitchen_completed_at": now_datetime(),
			"kitchen_outcome_reason": text,
		},
		update_modified=True,
	)
	invoice.add_comment(
		"Info", _("Kết thúc đơn: {0} → {1}. Lý do: {2}. Bởi {3}.").format(previous, outcome, text, actor)
	)
	# db_set không chạy hook on_update_after_submit (hook đó cũng chỉ xét đơn Paid) -> nhả thẻ bằng release_buzzer.
	from ..doctype.pos_invoice_hooks.pos_invoice_hooks import PosInvoiceHooks

	PosInvoiceHooks.release_buzzer(invoice, method="resolve_open_order")


def _resolve_open_order(invoice_name, outcome, reason=None, note=None):
	"""Kết thúc MỘT đơn dở (đã thanh toán, đang Chưa làm / Đã làm) với kết quả + lý do (kitchen_status.set_terminal).

	Không có xử lý hàng loạt: mỗi đơn một lý do (chủ dự án chốt 2026-11-23).
	"""
	from ..doctype.pos_invoice_hooks import kitchen_status as KS

	if outcome not in KS.RESOLVE_OUTCOMES:
		frappe.throw(_("Kết quả không hợp lệ. Chọn: {0}.").format(", ".join(KS.RESOLVE_OUTCOMES)))
	from ..doctype.pos_invoice_hooks.order_return import lock_invoice

	lock_invoice(invoice_name)  # không chạy chồng với trả đơn (2026-12-05)
	invoice = frappe.get_doc("POS Invoice", invoice_name)
	if invoice.docstatus != 1 or cint(invoice.get("is_return")) or invoice.status not in (*SOLD_STATUSES, "Consolidated"):
		frappe.throw(_("Đơn {0} chưa thanh toán hoặc không phải đơn bán.").format(invoice_name))
	current = invoice.custom_kitchen_status or KS.KS_TODO
	if current not in KS.KITCHEN_BLOCK_STATUSES:
		frappe.throw(_("Đơn {0} đã kết thúc ({1}).").format(invoice_name, current))
	reason = (reason or "").strip()
	# Giao bình thường (Đã làm -> Đã hoàn thành) không cần lý do; mọi trường hợp khác bắt buộc.
	if not (outcome == KS.KS_COMPLETED and current == KS.KS_PREPARED) and not reason:
		frappe.throw(_("Nhập lý do khi chuyển đơn {0} từ '{1}' sang '{2}'.").format(invoice_name, current, outcome))
	if invoice.status == "Consolidated":
		text = "; ".join(x.strip() for x in (reason, note or "") if x and x.strip())
		if not text:
			frappe.throw(_("Nhập lý do khi xử lý đơn {0}.").format(invoice_name))
		_resolve_consolidated(invoice, outcome, text)
	else:
		KS.set_terminal(invoice, outcome, reason, note)
	return {
		"invoice_name": invoice.name,
		"kitchen_status": outcome,
		"buzzer_number": _buzzer_number(invoice.buzzer),
	}


@frappe.whitelist()
def resolve_open_order(invoice_name, outcome, reason=None, note=None):
	"""Thu ngân / quản lý kết thúc một đơn dở: "Đã hoàn thành", "Khách không nhận", "Không thực hiện được".

	Lý do bắt buộc trừ "Đã hoàn thành" từ "Đã làm". Ghi người/giờ, lý do (kitchen_outcome_reason), comment; nhả thẻ bàn.
	Dùng bởi nút "Xử lý đơn" trên form POS Invoice (Desk, quản lý).
	"""
	_require_sale_role()
	return _resolve_open_order(invoice_name, outcome, reason, note)
