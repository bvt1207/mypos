"""API trả đơn cho màn Đơn hàng (/pos) — mypos 0.5.0 (2026-12-05). Quy tắc: docs/rules/returns.md; logic: order_return.py.

Ai được trả (2026-12-05, đổi trong 0.5.0): POS CASHIER, POS MANAGER, System Manager, Administrator (`RETURN_ROLE_KEYS` trên
pos_api._pos_roles()). POS KITCHEN (không kèm role trên) -> PermissionError.
Đơn phải thuộc POS Profile của người thao tác (cùng hàm xác định profile với màn Đơn hàng: resolve_pos_profile_name; người không phải quản lý
phải nằm trong "Applicable for Users" của profile — require_membership). Ca đang mở / lý do / tiền mặt / request_id: order_return + _return_once.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from ..doctype.branch_config.branch_config import resolve_pos_profile_name
from ..doctype.pos_invoice_hooks import order_return as R
from .pos_api import _pos_roles, retry_on_lock_conflict

REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")


# Khóa của pos_api._pos_roles() được trả đơn — MỘT nơi (đổi quyền chỉ sửa ở đây). "manager" gồm System Manager / Administrator.
RETURN_ROLE_KEYS = ("manager", "cashier")


def _require_return_role():
	roles = _pos_roles()
	if not any(roles[k] for k in RETURN_ROLE_KEYS):
		frappe.throw(_("Bạn không có quyền trả đơn (cần role POS CASHIER hoặc POS MANAGER)."), frappe.PermissionError)
	return roles


def _load(invoice_name, roles=None):
	"""Đơn gốc trong phạm vi chi nhánh của người thao tác (ngoài phạm vi = như không tồn tại)."""
	roles = roles or _pos_roles()
	if not invoice_name or not frappe.db.exists("POS Invoice", invoice_name):
		frappe.throw(_("Không tìm thấy đơn."), frappe.DoesNotExistError)
	invoice = frappe.get_doc("POS Invoice", invoice_name)
	# Thu ngân: bắt buộc thuộc Applicable for Users của POS Profile (không rơi sang "profile đang bật duy nhất").
	if invoice.pos_profile != resolve_pos_profile_name(require_membership=not roles["manager"]):
		frappe.throw(_("Không tìm thấy đơn."), frappe.DoesNotExistError)
	return invoice


def _options_payload(invoice, info):
	from ..doctype.mypos_option_group.option_resolver import read_line_options

	rows = {r.name: r for r in invoice.items}
	lines = []
	for ln in info["lines"]:
		row = rows[ln["row"]]
		lines.append({**ln, "options": read_line_options(row.get("options"), row.get("sugar_level"), row.get("ice_level"))})
	from .pos_api import _apply_gift_names

	_apply_gift_names(lines)
	return {
		"invoice_name": invoice.name,
		"mode": info["mode"],
		"reason": info["reason"],
		"paid": info["paid"],
		"refunded": info["refunded"],
		"refundable": max(flt(info["paid"] - info["refunded"]), 0),
		"cash_mode": info["cash_mode"] or "",
		"currency": invoice.currency,
		"lines": lines,
	}


@frappe.whitelist()
def get_return_options(invoice_name):
	"""Các dòng trả được của đơn: {mode: partial|full_only|blocked, reason, paid, refunded, refundable, lines[...]}."""
	roles = _require_return_role()
	invoice = _load(invoice_name, roles)
	return _options_payload(invoice, R.analyze(invoice))


@frappe.whitelist()
def preview_return(invoice_name, items):
	"""Số tiền hoàn do server tính cho lựa chọn `items` = [{row, qty}] (dựng chứng từ trong bộ nhớ, không lưu)."""
	roles = _require_return_role()
	invoice = _load(invoice_name, roles)
	info = R.analyze(invoice)
	if info["mode"] == R.MODE_BLOCKED:
		frappe.throw(info["reason"])
	selected = R.normalize_selection(info, items)
	_ret, target, is_final = R.build_return(invoice, selected, info)
	return {"refund": target, "is_final": is_final, "cash_mode": info["cash_mode"], "currency": invoice.currency}


@frappe.whitelist(methods=["POST"])
def return_order(invoice_name, items, reason, request_id):
	"""Trả đơn: tạo + submit POS Invoice trả hàng (is_return = 1, return_against = đơn gốc), hoàn tiền mặt.

	Khóa dòng đơn gốc (FOR UPDATE) rồi mới kiểm điều kiện -> không chạy chồng với pha chế bấm "Đã làm" / lần trả khác.
	request_id (UUID của client, mỗi lần mở hộp trả): đã có chứng từ cùng request_id -> trả lại chứng từ đó, không tạo mới.
	Chứng từ do thu ngân của ca sở hữu (owner) để đóng ca gom được; người thao tác thật ghi ở custom_return_by.
	"""
	roles = _require_return_role()
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Nhập lý do trả hàng."))
	if len(reason) > R.REASON_MAX:
		frappe.throw(_("Lý do quá dài (tối đa {0} ký tự).").format(R.REASON_MAX))
	request_id = (request_id or "").strip()
	if not REQUEST_ID_RE.match(request_id):
		frappe.throw(_("Mã yêu cầu không hợp lệ. Mở lại hộp trả đơn."))
	actor = frappe.session.user
	return retry_on_lock_conflict(lambda: _return_once(invoice_name, items, reason, request_id, actor, roles))


@frappe.whitelist(methods=["POST"])
def mark_return_printed(return_name):
	"""Ghi "Đã in" cho phiếu trả hàng (gọi sau sự kiện afterprint của trình duyệt — như hóa đơn thường ở màn Đã thanh toán).

	Chỉ chứng từ trả (is_return = 1, đã submit) thuộc POS Profile của người gọi; role được trả đơn. In lại: giữ lần in đầu,
	cập nhật lần in cuối (custom_receipt_printed_at / _by). Không mở / sửa được gì khác.
	"""
	roles = _require_return_role()
	if not return_name or not frappe.db.exists("POS Invoice", return_name):
		frappe.throw(_("Không tìm thấy chứng từ trả."), frappe.DoesNotExistError)
	ret = frappe.get_doc("POS Invoice", return_name)
	if not cint(ret.get("is_return")) or ret.docstatus != 1:
		frappe.throw(_("{0} không phải chứng từ trả hàng.").format(return_name))
	if ret.pos_profile != resolve_pos_profile_name(require_membership=not roles["manager"]):
		frappe.throw(_("Không tìm thấy chứng từ trả."), frappe.DoesNotExistError)
	ret.db_set({"custom_receipt_printed": 1, "custom_receipt_printed_at": now_datetime(),
		"custom_receipt_printed_by": frappe.session.user}, update_modified=False)
	from ..doctype.pos_invoice_hooks.change_feed import bump

	bump(ret.pos_profile)
	return {"return_name": ret.name, "receipt_printed": 1}


def _existing(request_id, invoice_name):
	name = frappe.db.get_value("POS Invoice", {"custom_return_request_id": request_id, "is_return": 1, "docstatus": 1},
		["name", "return_against", "grand_total"], as_dict=True)
	if not name:
		return None
	if name.return_against != invoice_name:
		frappe.throw(_("Mã yêu cầu đã dùng cho đơn khác. Mở lại hộp trả đơn."))
	return name


def _return_once(invoice_name, items, reason, request_id, actor, roles=None):
	_load(invoice_name, roles)  # phạm vi chi nhánh (trước khi khóa)
	return create_return(invoice_name, items, reason, request_id, actor)


def create_return(invoice_name, items, reason, request_id, actor):
	"""Phần lõi của return_order SAU khi đã kiểm quyền + phạm vi chi nhánh (selfcheck gọi thẳng). Không commit."""
	from .customer_order_api import _as_user

	R.lock_invoice(invoice_name)
	done = _existing(request_id, invoice_name)
	if done:
		return _result(invoice_name, done.name, -flt(done.grand_total), idempotent=True)

	invoice = frappe.get_doc("POS Invoice", invoice_name)  # đọc lại sau khi khóa
	info = R.analyze(invoice)
	if info["mode"] == R.MODE_BLOCKED:
		frappe.throw(info["reason"])
	selected = R.normalize_selection(info, items)
	ret, target, _is_final = R.build_return(invoice, selected, info)
	ret.custom_return_reason = reason
	ret.custom_return_by = actor
	ret.custom_return_at = now_datetime()
	ret.custom_return_request_id = request_id
	ret.flags.ignore_permissions = True

	try:
		with R.return_context(invoice.name), _as_user(info["shift"].user):
			ret.insert()
			ret.submit()
	except frappe.ValidationError as e:
		text = str(e)
		if "redeem" in text.lower() or "loyalty" in text.lower():
			frappe.throw(_("Không trả được: điểm tích của đơn này đã được dùng ở đơn khác ({0}).").format(text[:200]))
		raise

	original = R.refresh_original(invoice.name)
	original.add_comment(
		"Info",
		_("Trả đơn {0}: hoàn tiền mặt {1}. Lý do: {2}. Bởi {3}.").format(
			ret.name, frappe.format_value(target, {"fieldtype": "Currency", "options": "currency"}, original), reason, actor
		),
	)
	return _result(invoice.name, ret.name, target)


def _result(invoice_name, return_name, refund, idempotent=False):
	state = frappe.db.get_value("POS Invoice", invoice_name, ["custom_return_state", "custom_returned_amount"], as_dict=True)
	return {
		"invoice_name": invoice_name,
		"return_name": return_name,
		"refund": flt(refund),
		"return_state": state.custom_return_state or "",
		"returned_amount": flt(state.custom_returned_amount),
		"idempotent": cint(idempotent),
	}
