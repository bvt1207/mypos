"""Trả đơn (POS Invoice is_return = 1) — MỘT nơi cho quy tắc, dựng chứng từ trả và chặn đường vòng (mypos 0.5.0, 2026-12-05).

Quy tắc: docs/rules/returns.md. API: mypos.mypos.api.return_api.

- Đơn được trả: đơn bán đã thu tiền (docstatus 1, status Paid / Credit Note Issued), chưa gộp, thuộc ca đang mở của POS Profile
  (owner = thu ngân của ca, giờ ghi sổ >= giờ mở ca), POS Profile có Mode of Payment loại Cash.
- Dòng: món không pha chế (custom_send_to_kitchen = 0) luôn trả được; món pha chế (kể cả dòng tặng) chỉ khi đơn đang
  "Chưa làm" / "Không thực hiện được". Số lượng <= đã mua - đã trả.
- Đơn có hàng tặng / đổi điểm / phụ phí Actual khác phụ thu topping: chỉ trả TOÀN BỘ. Còn lại trả một phần được.
- Tiền hoàn mỗi dòng = net_amount gốc (đã phân bổ giảm hóa đơn) x q / qty gốc + phụ thu topping x q; lần trả cuối = đã thu -
  đã hoàn (không lệch 1 đồng). Hoàn CHỈ tiền mặt (Mode of Payment Cash của POS Profile), một dòng thanh toán âm.
- Chứng từ trả chỉ được lưu / submit trong ngữ cảnh `return_context` (frappe.local, chỉ code server đặt được) — mọi đường khác
  (Desk Create > Return, REST /api/resource, make_sales_return + insert, import) bị guard_return chặn ở validate / before_submit.
"""

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime

from .kitchen_status import KS_PREPARED, KS_RETURNED, KS_TODO, OUTCOME_FAILED, SOLD_STATUSES, is_terminal

RETURN_STATE_PARTIAL = "Đã trả một phần"
RETURN_STATE_FULL = "Đã trả toàn bộ"
# Trạng thái pha chế (cả đơn) cho phép trả dòng pha chế.
RETURNABLE_KITCHEN_STATUSES = (KS_TODO, OUTCOME_FAILED)

MODE_PARTIAL = "partial"
MODE_FULL_ONLY = "full_only"
MODE_BLOCKED = "blocked"

GUARD_MSG = _("Chứng từ trả hàng chỉ được tạo từ màn Đơn hàng của MYPOS (nút \"Trả đơn\"), không tạo từ Desk / API khác.")
LOCKED_KITCHEN_MSG = _("Đã pha chế, không thể trả")
REASON_MAX = 500
REQUEST_ID_MAX = 64

_CTX_ATTR = "mypos_return_ctx"


# --- Chặn đường vòng ------------------------------------------------------------------------------


@contextmanager
def return_context(original_name):
	"""Cho phép lưu / submit chứng từ trả của đúng `original_name` trong khối này (chỉ code server gọi được)."""
	prev = getattr(frappe.local, _CTX_ATTR, None)
	setattr(frappe.local, _CTX_ATTR, original_name)
	try:
		yield
	finally:
		setattr(frappe.local, _CTX_ATTR, prev)


def guard_return(doc):
	"""validate / before_submit của POS Invoice: chứng từ trả ngoài return_context -> chặn (PermissionError)."""
	if not cint(doc.get("is_return")):
		return
	ctx = getattr(frappe.local, _CTX_ATTR, None)
	if ctx and ctx == doc.get("return_against"):
		return
	frappe.throw(GUARD_MSG, frappe.PermissionError)


def lock_invoice(name):
	"""Khóa dòng POS Invoice (SELECT ... FOR UPDATE) tới hết giao dịch: trả đơn và đổi trạng thái pha chế không chạy chồng."""
	frappe.db.sql("select name from `tabPOS Invoice` where name = %s for update", (name,))


# --- Đọc số đã trả --------------------------------------------------------------------------------


def returned_qty_map(invoice_names):
	"""{tên dòng POS Invoice Item gốc: số lượng đã trả (dương)} — chứng từ trả đã submit. MỘT truy vấn."""
	names = [n for n in (invoice_names or []) if n]
	if not names:
		return {}
	rows = frappe.db.sql(
		"""select c.pos_invoice_item, -sum(c.qty) as qty
		from `tabPOS Invoice Item` c join `tabPOS Invoice` p on p.name = c.parent
		where p.is_return = 1 and p.docstatus = 1 and p.return_against in %(names)s and ifnull(c.pos_invoice_item, '') != ''
		group by c.pos_invoice_item""",
		{"names": tuple(names)},
		as_dict=True,
	)
	return {r.pos_invoice_item: flt(r.qty) for r in rows}


def returns_of(invoice_name):
	"""Chứng từ trả đã submit của một đơn, cũ trước."""
	return frappe.get_all(
		"POS Invoice",
		filters={"is_return": 1, "docstatus": 1, "return_against": invoice_name},
		fields=["name", "grand_total", "rounded_total", "custom_return_reason", "custom_return_by", "custom_return_at", "creation",
			"custom_receipt_printed"],
		order_by="creation asc",
	)


def invoice_amount(doc):
	return flt(doc.get("rounded_total") or doc.get("grand_total"))


def refunded_total(invoice_name):
	"""Tổng tiền đã hoàn (dương) của một đơn."""
	return flt(sum(-invoice_amount(r) for r in returns_of(invoice_name)))


def remaining_qty(invoice, returned=None):
	"""{tên dòng: số lượng còn lại} của đơn (đã trừ phần trả)."""
	returned = returned_qty_map([invoice.name]) if returned is None else returned
	return {row.name: flt(row.qty) - flt(returned.get(row.name)) for row in invoice.items}


def net_items(invoice_names, rows):
	"""Lọc dòng hàng theo số lượng còn lại: rows = [{parent, name, qty, ...}] -> qty còn lại, bỏ dòng đã trả hết.

	Dùng cho màn Pha chế / TV / hàng chờ thu ngân / Đơn của tôi (đơn trả một phần)."""
	returned = returned_qty_map(invoice_names)
	if not returned:
		return rows
	out = []
	for r in rows:
		left = flt(r.get("qty")) - flt(returned.get(r.get("name")))
		if left <= 0:
			continue
		r["qty"] = left
		out.append(r)
	return out


# --- Điều kiện ------------------------------------------------------------------------------------


def _is_kitchen_line(row):
	"""Dòng cần pha chế: cờ khác 0 (trống / dòng tặng = cần pha chế, như has_kitchen_items)."""
	return row.get("custom_send_to_kitchen") != 0


def _open_shift(pos_profile):
	rows = frappe.get_all(
		"POS Opening Entry",
		filters={"pos_profile": pos_profile, "status": "Open", "docstatus": 1},
		fields=["name", "user", "period_start_date"],
		order_by="period_start_date desc",
		limit=1,
	)
	return rows[0] if rows else None


def _cash_mode(profile):
	"""Mode of Payment loại Cash của POS Profile (pos_api._resolve_mode_of_payment, dict {name, account, type}); không có -> None."""
	from mypos.mypos.api.pos_api import _resolve_mode_of_payment

	try:
		return _resolve_mode_of_payment(profile, mode_type="Cash")
	except frappe.ValidationError:
		return None


def _has_other_actual_tax(invoice):
	from mypos.mypos.api.pos_api import _is_surcharge_row

	return any(t.charge_type == "Actual" and not _is_surcharge_row(t) and flt(t.tax_amount) for t in invoice.get("taxes") or [])


def analyze(invoice):
	"""Khả năng trả của một đơn (doc POS Invoice đã đọc). Không ném lỗi.

	Trả {mode, reason, shift, cash_mode, paid, refunded, lines: [{row, ..., returnable_qty, locked, lock_reason}]}.
	mode: "partial" (chọn từng dòng / số lượng), "full_only" (chỉ trả toàn bộ phần còn lại), "blocked".
	"""
	result = {"mode": MODE_BLOCKED, "reason": "", "shift": None, "cash_mode": None, "lines": [],
		"paid": invoice_amount(invoice), "refunded": 0.0, "full_only_reason": ""}

	def blocked(reason):
		result["reason"] = reason
		return result

	if invoice.docstatus != 1 or cint(invoice.get("is_return")):
		return blocked(_("Chỉ trả được đơn bán đã thanh toán."))
	if invoice.get("consolidated_invoice") or invoice.status == "Consolidated":
		return blocked(_("Đơn đã gộp khi đóng ca: xử lý trả hàng ngoài MYPOS (kế toán)."))
	if invoice.status not in SOLD_STATUSES:
		return blocked(_("Đơn ở trạng thái {0}, không trả được.").format(invoice.status))

	shift = _open_shift(invoice.pos_profile)
	if not shift:
		return blocked(_("POS Profile {0} không có ca đang mở: chỉ trả đơn trong ca đang mở.").format(invoice.pos_profile))
	result["shift"] = shift
	posted = get_datetime(f"{invoice.posting_date} {invoice.posting_time}")
	if invoice.owner != shift.user or posted < get_datetime(shift.period_start_date):
		return blocked(_("Đơn không thuộc ca đang mở ({0}): chỉ trả đơn của ca hiện tại.").format(shift.name))

	profile = frappe.get_cached_doc("POS Profile", invoice.pos_profile)
	cash = _cash_mode(profile)
	if not cash:
		return blocked(_("POS Profile {0} chưa có Mode of Payment loại tiền mặt (Cash): không hoàn tiền được.").format(profile.name))
	result["cash_mode"] = cash["name"]
	result["cash"] = cash

	from mypos.mypos.api.pos_api import _size_labels

	returned = returned_qty_map([invoice.name])
	result["refunded"] = refunded_total(invoice.name)
	kitchen = invoice.get("custom_kitchen_status") or KS_TODO
	kitchen_ok = kitchen in RETURNABLE_KITCHEN_STATUSES
	sizes = _size_labels([row.item_code for row in invoice.items])
	lines = []
	for row in invoice.items:
		left = flt(row.qty) - flt(returned.get(row.name))
		locked = _is_kitchen_line(row) and not kitchen_ok and left > 0
		lines.append({
			"row": row.name,
			"item_code": row.item_code,
			"item_name": row.item_name,
			"size": sizes.get(row.item_code, ""),
			"qty": flt(row.qty),
			"returned_qty": flt(returned.get(row.name)),
			"remaining_qty": max(left, 0),
			"returnable_qty": 0 if locked else max(left, 0),
			"locked": locked,
			"lock_reason": LOCKED_KITCHEN_MSG if locked else "",
			"send_to_kitchen": 1 if _is_kitchen_line(row) else 0,
			"is_free_item": cint(row.get("is_free_item")),
			"unit_refund": _unit_refund(row),
		})
	result["lines"] = lines

	if not any(ln["remaining_qty"] > 0 for ln in lines):
		return blocked(_("Đơn đã trả toàn bộ."))
	if not any(ln["returnable_qty"] > 0 for ln in lines):
		return blocked(_("Đơn đã pha chế ({0}): không còn món nào trả được.").format(kitchen))

	full_reason = full_only_reason(invoice)
	if full_reason:
		result["full_only_reason"] = full_reason
		if any(ln["locked"] for ln in lines) or any(ln["returned_qty"] for ln in lines):
			return blocked(_("{0} Đơn có món đã pha chế nên không trả toàn bộ được.").format(full_reason))
		result["mode"] = MODE_FULL_ONLY
		result["reason"] = full_reason
		return result
	result["mode"] = MODE_PARTIAL
	return result


def full_only_reason(invoice):
	"""Lý do đơn chỉ được trả toàn bộ ("" = trả một phần được)."""
	if any(cint(r.get("is_free_item")) for r in invoice.items):
		return _("Đơn có hàng tặng: chỉ trả toàn bộ.")
	if flt(invoice.get("redeemed_points")) > 0:
		return _("Đơn có đổi điểm: chỉ trả toàn bộ.")
	if _has_other_actual_tax(invoice):
		return _("Đơn có phụ phí cố định: chỉ trả toàn bộ.")
	return ""


def _unit_refund(row):
	"""Tiền hoàn ước tính mỗi đơn vị của dòng (net đã phân bổ giảm hóa đơn + phụ thu topping), để hiển thị."""
	from ..mypos_option_group.option_resolver import line_surcharge

	qty = flt(row.qty)
	if not qty:
		return 0.0
	surcharge = 0.0 if cint(row.get("is_free_item")) else line_surcharge(row.get("options"))
	return flt(flt(row.net_amount) / qty + surcharge)


def normalize_selection(info, items):
	"""items = [{row, qty}] hoặc {row: qty} -> {row: qty>0} hợp lệ theo `info` (analyze). Lỗi -> frappe.throw."""
	if isinstance(items, str):
		items = frappe.parse_json(items or "[]")
	if isinstance(items, dict):
		items = [{"row": k, "qty": v} for k, v in items.items()]
	by_row = {ln["row"]: ln for ln in info["lines"]}
	selected = {}
	for it in items or []:
		row = (it or {}).get("row")
		qty = flt((it or {}).get("qty"))
		if not qty:
			continue
		if row not in by_row:
			frappe.throw(_("Dòng hàng không thuộc đơn."))
		if qty < 0 or qty != int(qty):
			frappe.throw(_("Số lượng trả không hợp lệ."))
		ln = by_row[row]
		if ln["locked"]:
			frappe.throw(_("{0}: {1}.").format(ln["item_name"], LOCKED_KITCHEN_MSG))
		if qty > ln["returnable_qty"]:
			frappe.throw(_("{0}: chỉ còn trả được {1}.").format(ln["item_name"], int(ln["returnable_qty"])))
		selected[row] = selected.get(row, 0) + int(qty)
	if not selected:
		frappe.throw(_("Chọn ít nhất một món để trả."))
	if info["mode"] == MODE_FULL_ONLY:
		want = {ln["row"]: int(ln["remaining_qty"]) for ln in info["lines"] if ln["remaining_qty"] > 0}
		if selected != want:
			frappe.throw(info["reason"] or _("Đơn này chỉ trả toàn bộ."))
	return selected


# --- Dựng chứng từ trả ----------------------------------------------------------------------------


def build_return(invoice, selected, info):
	"""Chứng từ trả (chưa lưu) cho `selected` = {dòng gốc: số lượng}. Tiền hoàn đúng quy tắc, một dòng Cash âm."""
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return

	from mypos.mypos.api.pos_api import _is_surcharge_row

	from ..mypos_option_group.option_resolver import line_surcharge

	from mypos.mypos.api.customer_order_api import _as_user

	original_rows = {r.name: r for r in invoice.items}
	# make_sales_return kiểm quyền create POS Invoice của user hiện tại (mapper) -> dựng dưới user thu ngân của ca (cùng user lưu chứng từ).
	# Quyền trả đơn đã kiểm ở return_api (System Manager theo PERMS chỉ Read POS Invoice nhưng được trả đơn).
	with _as_user(info["shift"].user):
		ret = make_sales_return(invoice.name)
	keep = []
	for r in ret.items:
		q = selected.get(r.get("pos_invoice_item"))
		if not q:
			continue
		o = original_rows[r.pos_invoice_item]
		r.qty = -q
		r.stock_qty = -q * flt(r.get("conversion_factor") or 1)
		r.warehouse = o.warehouse  # không để ERPNext đổi sang default_warehouse_for_sales_return
		keep.append(r)
	for i, r in enumerate(keep, 1):
		r.idx = i
	ret.set("items", keep)
	ret.set("packed_items", [])  # ERPNext dựng lại theo Product Bundle x số lượng trả khi validate

	# Không mang dữ liệu thanh toán / pha chế / thẻ / điểm của đơn gốc sang chứng từ trả.
	for field, value in (("payment_code", None), ("payment_status", None), ("transaction_ref", None), ("sepay_payment_log", None),
			("buzzer", None), ("custom_kitchen_status", None), ("redeemed_points", 0), ("order_note", None),
			("custom_return_state", None), ("custom_returned_amount", 0)):
		if ret.meta.has_field(field):
			ret.set(field, value)

	# Phụ thu topping theo số lượng trả (giá đã lưu lúc bán), không lấy nguyên dòng Actual của đơn gốc.
	surcharge = sum(q * line_surcharge(original_rows[row].get("options")) for row, q in selected.items()
		if not cint(original_rows[row].get("is_free_item")))
	for t in ret.get("taxes") or []:
		if _is_surcharge_row(t):
			t.tax_amount = -flt(surcharge)

	remaining = {ln["row"]: ln["remaining_qty"] for ln in info["lines"]}
	is_final = all(int(selected.get(row, 0)) == int(left) for row, left in remaining.items() if left > 0)
	paid, refunded = info["paid"], info["refunded"]
	if is_final:
		target = paid - refunded
	else:
		target = sum(round(flt(original_rows[row].net_amount) * q / flt(original_rows[row].qty)) for row, q in selected.items())
		target += surcharge
	target = flt(round(target))
	if target <= 0 or target > paid - refunded + 0.001:
		frappe.throw(_("Số tiền hoàn không hợp lệ ({0}).").format(target))

	ret.disable_rounded_total = 1
	ret.additional_discount_percentage = 0
	ret.discount_amount = 0
	ret.apply_discount_on = "Grand Total"
	ret.calculate_taxes_and_totals()
	gross = -flt(ret.grand_total)
	ret.discount_amount = -flt(gross - target)
	ret.calculate_taxes_and_totals()
	if abs(-flt(ret.grand_total) - target) > 0.001:
		frappe.throw(_("Không tính được tiền hoàn chính xác ({0} / {1}).").format(-flt(ret.grand_total), target))

	ret.set("payments", [])
	cash = info["cash"]
	ret.append("payments", {"mode_of_payment": cash["name"], "account": cash.get("account"), "type": cash.get("type"),
		"amount": -target})
	return ret, target, is_final


# --- Cập nhật đơn gốc sau khi trả -----------------------------------------------------------------


def refresh_original(invoice_name, set_kitchen=True):
	"""Tính lại trạng thái trả của đơn gốc từ DB: custom_returned_amount, custom_return_state; trả toàn bộ -> pha chế
	"Đã trả hàng" (nếu chưa kết thúc) + nhả thẻ bàn; trả hết món pha chế mà còn món quầy (đang Chưa làm) -> "Đã làm".
	db_set (on_change tăng phiên bản thay đổi). Dùng sau khi trả và khi hủy chứng từ trả."""
	invoice = frappe.get_doc("POS Invoice", invoice_name)
	returned = returned_qty_map([invoice.name])
	left = remaining_qty(invoice, returned)
	refunded = refunded_total(invoice.name)
	if not refunded and not any(returned.values()):
		state = None
	elif all(v <= 0 for v in left.values()):
		state = RETURN_STATE_FULL
	else:
		state = RETURN_STATE_PARTIAL
	values = {"custom_returned_amount": refunded, "custom_return_state": state}
	kitchen = invoice.get("custom_kitchen_status") or KS_TODO
	if set_kitchen and state == RETURN_STATE_FULL and not is_terminal(kitchen):
		values["custom_kitchen_status"] = KS_RETURNED
		values["kitchen_completed_by"] = frappe.session.user
		values["kitchen_completed_at"] = now_datetime()
	elif set_kitchen and state == RETURN_STATE_PARTIAL and kitchen == KS_TODO:
		kitchen_left = any(left[r.name] > 0 and _is_kitchen_line(r) for r in invoice.items)
		if not kitchen_left:
			values["custom_kitchen_status"] = KS_PREPARED
			if invoice.meta.has_field("kitchen_done_at"):
				values["kitchen_done_at"] = now_datetime()
	invoice.db_set(values, update_modified=True)
	if values.get("custom_kitchen_status") == KS_RETURNED:
		from .pos_invoice_hooks import PosInvoiceHooks

		PosInvoiceHooks.release_buzzer(invoice, method="order_return")
	from .change_feed import bump

	bump(invoice.pos_profile)
	return invoice


def kitchen_lines_left(invoice):
	"""Còn món pha chế chưa trả hết không (dùng cho set_kitchen_status)."""
	left = remaining_qty(invoice)
	return any(left[r.name] > 0 and _is_kitchen_line(r) for r in invoice.items)
