"""POS Shift Report — mỗi dòng một ca POS (POS Opening Entry), kèm số hóa đơn, tiền theo loại thanh toán, biểu đồ theo giờ (mypos 0.4.0).

Gắn hóa đơn vào ca — ĐÚNG như ERPNext đóng ca (`pos_closing_entry.build_invoice_query`, docs/rules/reports.md §5):
- Ca đã đóng (có POS Closing Entry đã submit): đúng danh sách `POS Closing Entry.pos_invoices` (vẫn đúng sau khi hóa đơn gộp thành Sales Invoice).
- Ca đang mở: POS Invoice cùng POS Profile, owner = Cashier của ca, docstatus 1, chưa gộp, Timestamp(posting_date, posting_time) trong
  [giờ mở ca, hiện tại].
- Không tính: đơn nháp; đơn trả hàng không đếm vào "Number of Invoices" nhưng có trong tổng tiền (số âm) như phiếu đóng ca.
- "Cancelled Invoices": POS Invoice docstatus 2 (nháp hủy hoặc đã thu rồi hủy) cùng POS Profile + owner, posting trong khoảng ca.
- Ca qua nửa đêm: so theo mốc thời gian đầy đủ, không theo ngày. Hóa đơn ngoài giờ ca: không thuộc ca nào.
Tiền: Total Amount = tổng grand_total (sau CTKM + phụ thu, trước làm tròn). Cash = thanh toán loại Cash − change_amount (tiền thực thu);
Bank / QR = mọi loại khác (Bank, cả General / Phone nếu có).
Biểu đồ: số hóa đơn theo giờ 0-23 của posting_time (giờ site Asia/Ho_Chi_Minh). Doanh thu theo giờ ở report_summary (cùng một trục với số hóa đơn
thì cột không đọc được).
Group By (Shift mặc định | Day | Cashier | POS Profile | Branch): cộng dồn các dòng ca; ô tóm tắt + biểu đồ không đổi theo Group By.
Dòng Total cuối bảng (0.5.0, `total_row`): cộng cột số, Average tính lại; khớp ô tóm tắt (Invoices, Total Amount, Average, Returns).
Ô Cashier: `get_cashiers` (chỉ thu ngân của POS Profile được xem); POS MANAGER chỉ có Select trên User (không Read).
Quyền: report chỉ POS MANAGER + System Manager. Không phải System Manager: chỉ POS Profile đọc được theo User Permission (frappe.get_list);
lọc Branch / POS Profile ngoài quyền -> lỗi quyền. Khoảng ngày tối đa MAX_DAYS.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder import functions as fn
from frappe.utils import add_days, cint, date_diff, flt, get_datetime, getdate, now_datetime, nowdate

MAX_DAYS = 92
STATUS_ALL = "All"
GROUP_SHIFT = "Shift"
# Group By (2026-12-05): giá trị -> (khóa của dòng ca, nhãn cột, fieldtype, options)
GROUPS = {
	"Day": ("day", "Day", "Date", None),
	"Cashier": ("cashier", "Cashier", "Link", "User"),
	"POS Profile": ("pos_profile", "POS Profile", "Link", "POS Profile"),
	"Branch": ("branch", "Branch", "Link", "Branch"),
}


def _is_admin():
	return frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()


def allowed_profiles():
	"""POS Profile user được xem; None = không giới hạn (System Manager)."""
	if _is_admin():
		return None
	return set(frappe.get_list("POS Profile", pluck="name", limit_page_length=0))


def _profiles_for(filters):
	allowed = allowed_profiles()
	pp = frappe.qb.DocType("POS Profile")
	q = frappe.qb.from_(pp).select(pp.name, pp.branch)
	if filters.get("branch"):
		q = q.where(pp.branch == filters.branch)
	if filters.get("pos_profile"):
		q = q.where(pp.name == filters.pos_profile)
	rows = {r.name: r.branch for r in q.run(as_dict=True)}
	if allowed is not None:
		outside = [p for p in rows if p not in allowed]
		if (filters.get("pos_profile") or filters.get("branch")) and outside and not (set(rows) & allowed):
			frappe.throw(_("Bạn không có quyền xem chi nhánh / POS Profile này."), frappe.PermissionError)
		rows = {p: b for p, b in rows.items() if p in allowed}
	return rows


def _validate(filters):
	filters.from_date = getdate(filters.get("from_date") or add_days(nowdate(), -6))
	filters.to_date = getdate(filters.get("to_date") or nowdate())
	if filters.from_date > filters.to_date:
		frappe.throw(_("From Date phải trước To Date."))
	if date_diff(filters.to_date, filters.from_date) > MAX_DAYS:
		frappe.throw(_("Khoảng ngày tối đa {0} ngày.").format(MAX_DAYS))
	filters.shift_status = filters.get("shift_status") or STATUS_ALL
	filters.group_by = filters.get("group_by") or GROUP_SHIFT
	if filters.group_by != GROUP_SHIFT and filters.group_by not in GROUPS:
		frappe.throw(_("Group By không hợp lệ: {0}").format(filters.group_by))


def get_shifts(filters):
	"""Danh sách ca theo bộ lọc + quyền: [{opening, closing, pos_profile, branch, user, start, end, is_open}]."""
	profiles = _profiles_for(filters)
	if not profiles:
		return []
	op = DocType("POS Opening Entry")
	q = (
		frappe.qb.from_(op)
		.select(op.name, op.pos_profile, op.user, op.period_start_date, op.status, op.pos_closing_entry)
		.where(
			(op.docstatus == 1)
			& op.pos_profile.isin(list(profiles))
			& (op.period_start_date >= get_datetime(filters.from_date))
			& (op.period_start_date < get_datetime(add_days(filters.to_date, 1)))
		)
		.orderby(op.period_start_date)
	)
	if filters.get("cashier"):
		q = q.where(op.user == filters.cashier)
	rows = q.run(as_dict=True)
	closings = {}
	names = [r.name for r in rows]
	if names:
		ce = DocType("POS Closing Entry")
		for c in (
			frappe.qb.from_(ce).select(ce.name, ce.pos_opening_entry, ce.period_end_date)
			.where((ce.docstatus == 1) & ce.pos_opening_entry.isin(names)).run(as_dict=True)
		):
			closings[c.pos_opening_entry] = c
	now = now_datetime()
	out = []
	for r in rows:
		c = closings.get(r.name)
		is_open = c is None
		if filters.shift_status == "Open" and not is_open:
			continue
		if filters.shift_status == "Closed" and is_open:
			continue
		out.append(frappe._dict(opening=r.name, closing=c.name if c else None, pos_profile=r.pos_profile,
			branch=profiles.get(r.pos_profile), user=r.user, start=get_datetime(r.period_start_date),
			end=get_datetime(c.period_end_date) if c else None, window_end=get_datetime(c.period_end_date) if c else now,
			is_open=is_open))
	return out


def _shift_invoices(shift):
	"""Tên POS Invoice đã thu của ca (đúng cách ERPNext đóng ca)."""
	if shift.closing:
		return frappe.get_all("POS Invoice Reference", filters={"parent": shift.closing, "parenttype": "POS Closing Entry"},
			pluck="pos_invoice")
	inv = DocType("POS Invoice")
	ts = fn.Timestamp(inv.posting_date, inv.posting_time)
	return (
		frappe.qb.from_(inv).select(inv.name)
		.where(
			(inv.owner == shift.user) & (inv.docstatus == 1) & (inv.is_pos == 1) & (inv.pos_profile == shift.pos_profile)
			& (fn.IfNull(inv.consolidated_invoice, "") == "") & (ts >= shift.start) & (ts <= shift.window_end)
		)
		.run(pluck=True)
	)


def _cancelled_count(shift):
	inv = DocType("POS Invoice")
	ts = fn.Timestamp(inv.posting_date, inv.posting_time)
	return (
		frappe.qb.from_(inv).select(fn.Count(inv.name))
		.where(
			(inv.owner == shift.user) & (inv.docstatus == 2) & (inv.pos_profile == shift.pos_profile)
			& (fn.IfNull(inv.is_return, 0) == 0) & (ts >= shift.start) & (ts <= shift.window_end)
		)
		.run()[0][0]
	) or 0


def _hour(t):
	"""Giờ 0-23 của posting_time (MariaDB trả timedelta, đôi khi time / chuỗi)."""
	if t is None:
		return None
	if hasattr(t, "total_seconds"):
		return int(t.total_seconds() // 3600) % 24
	if hasattr(t, "hour"):
		return t.hour
	return cint(str(t).split(":")[0]) % 24


def compute(filters):
	"""Dữ liệu dùng chung cho execute + selfcheck: (rows, hourly_count[24], hourly_revenue[24])."""
	shifts = get_shifts(filters)
	inv_by_shift = {s.opening: _shift_invoices(s) for s in shifts}
	all_inv = sorted({n for names in inv_by_shift.values() for n in names})
	info, pay = {}, defaultdict(lambda: {"cash": 0.0, "bank": 0.0})
	if all_inv:
		inv = DocType("POS Invoice")
		for r in (
			frappe.qb.from_(inv)
			.select(inv.name, inv.grand_total, inv.change_amount, inv.is_return, inv.posting_time)
			.where(inv.name.isin(all_inv)).run(as_dict=True)
		):
			r.hour = _hour(r.posting_time)
			info[r.name] = r
		sip, mop = DocType("Sales Invoice Payment"), DocType("Mode of Payment")
		for r in (
			frappe.qb.from_(sip).left_join(mop).on(mop.name == sip.mode_of_payment)
			.select(sip.parent, sip.amount, mop.type)
			.where((sip.parenttype == "POS Invoice") & sip.parent.isin(all_inv)).run(as_dict=True)
		):
			pay[r.parent]["cash" if r.type == "Cash" else "bank"] += flt(r.amount)
	names = frappe._dict({u: frappe.db.get_value("User", u, "full_name") or u for u in {s.user for s in shifts}})
	hourly_count, hourly_revenue = [0] * 24, [0.0] * 24
	rows = []
	now = now_datetime()
	for s in shifts:
		invs = [info[n] for n in inv_by_shift[s.opening] if n in info]
		count = sum(1 for i in invs if not cint(i.is_return))
		# Chứng từ trả (2026-12-05): đếm + số tiền riêng (âm); Total / Cash là số ròng sau trả; Average theo hóa đơn bán.
		returns = sum(1 for i in invs if cint(i.is_return))
		returns_amount = sum(flt(i.grand_total) for i in invs if cint(i.is_return))
		sales = sum(flt(i.grand_total) for i in invs if not cint(i.is_return))
		total = sales + returns_amount
		cash = sum(pay[i.name]["cash"] - flt(i.change_amount) for i in invs)
		bank = sum(pay[i.name]["bank"] for i in invs)
		for i in invs:
			if not cint(i.is_return) and i.hour is not None:
				hourly_count[cint(i.hour)] += 1
				hourly_revenue[cint(i.hour)] += flt(i.grand_total)
		minutes = int(((s.end or now) - s.start).total_seconds() // 60)
		rows.append({
			"opening": s.opening, "closing": s.closing, "pos_profile": s.pos_profile, "branch": s.branch,
			"cashier": s.user, "cashier_name": names.get(s.user), "start": s.start,
			"end": str(s.end) if s.end else _("Open"), "duration": f"{minutes // 60}h {minutes % 60:02d}m",
			"invoices": count, "cancelled": _cancelled_count(s), "returns": returns, "returns_amount": returns_amount,
			"sales": sales, "total": total, "cash": cash, "bank": bank,
			"average": (sales / count) if count else 0,
		})
	return rows, hourly_count, hourly_revenue


def get_columns():
	return [
		{"label": _("POS Opening Entry"), "fieldname": "opening", "fieldtype": "Link", "options": "POS Opening Entry", "width": 170},
		{"label": _("POS Closing Entry"), "fieldname": "closing", "fieldtype": "Link", "options": "POS Closing Entry", "width": 170},
		{"label": _("POS Profile"), "fieldname": "pos_profile", "fieldtype": "Link", "options": "POS Profile", "width": 170},
		{"label": _("Branch"), "fieldname": "branch", "fieldtype": "Link", "options": "Branch", "width": 150},
		{"label": _("Cashier"), "fieldname": "cashier", "fieldtype": "Link", "options": "User", "width": 160},
		{"label": _("Cashier Name"), "fieldname": "cashier_name", "fieldtype": "Data", "width": 150},
		{"label": _("Start Time"), "fieldname": "start", "fieldtype": "Datetime", "width": 160},
		{"label": _("End Time"), "fieldname": "end", "fieldtype": "Data", "width": 160},
		{"label": _("Duration"), "fieldname": "duration", "fieldtype": "Data", "width": 90},
		{"label": _("Number of Invoices"), "fieldname": "invoices", "fieldtype": "Int", "width": 110},
		{"label": _("Cancelled Invoices"), "fieldname": "cancelled", "fieldtype": "Int", "width": 110},
		{"label": _("Returns"), "fieldname": "returns", "fieldtype": "Int", "width": 90},
		{"label": _("Returns Amount"), "fieldname": "returns_amount", "fieldtype": "Currency", "width": 130},
		{"label": _("Total Amount (Grand Total)"), "fieldname": "total", "fieldtype": "Currency", "width": 140},
		{"label": _("Cash (net of change)"), "fieldname": "cash", "fieldtype": "Currency", "width": 130},
		{"label": _("Bank / QR"), "fieldname": "bank", "fieldtype": "Currency", "width": 130},
		{"label": _("Average Invoice Value"), "fieldname": "average", "fieldtype": "Currency", "width": 130},
	]


def group_rows(rows, group_by):
	"""Cộng dồn dòng ca theo nhóm (Day = ngày mở ca). Average = Total / số hóa đơn của nhóm."""
	key, _label, _ft, _opt = GROUPS[group_by]
	acc = {}
	for r in rows:
		k = r["start"].date() if key == "day" else r.get(key)
		g = acc.setdefault(k, {"group": k, "cashier_name": r.get("cashier_name") if key == "cashier" else None,
			"shifts": 0, "invoices": 0, "cancelled": 0, "returns": 0, "returns_amount": 0.0, "sales": 0.0, "total": 0.0,
			"cash": 0.0, "bank": 0.0})
		g["shifts"] += 1
		for f in ("invoices", "cancelled", "returns", "returns_amount", "sales", "total", "cash", "bank"):
			g[f] += r[f]
	out = sorted(acc.values(), key=lambda g: str(g["group"] or ""))
	for g in out:
		g["average"] = (g["sales"] / g["invoices"]) if g["invoices"] else 0
	return out


TOTAL_FIELDS = ("invoices", "cancelled", "returns", "returns_amount", "total", "cash", "bank")


def total_row(rows, group_by=GROUP_SHIFT):
	"""Dòng Total cuối bảng (0.5.0). Cộng các cột số; Average Invoice Value TÍNH LẠI = tổng bán / tổng số hóa đơn (không cộng các
	giá trị trung bình); cột không cộng được (ca, thời gian, Duration...) để trống. Không dùng `add_total_row` của Frappe vì nó cộng cả
	cột Average (client `report_column_total` và Excel export `query_report.add_total_row`, Frappe 16.61).
	Nhãn "Total" ở cột đầu (Shift: opening; nhóm: group), trừ Group By Day (cột Date: nhãn chỉ dựng ở formatter .js)."""
	row = {"is_total_row": 1}
	for f in TOTAL_FIELDS:
		row[f] = sum(r[f] for r in rows)
	row["sales"] = sum(r["sales"] for r in rows)
	row["average"] = (row["sales"] / row["invoices"]) if row["invoices"] else 0
	if group_by == GROUP_SHIFT:
		row["opening"] = _("Total")
	else:
		row["shifts"] = sum(r["shifts"] for r in rows)
		row["group"] = None if group_by == "Day" else _("Total")
	return row


def get_group_columns(group_by):
	_key, label, fieldtype, options = GROUPS[group_by]
	cols = [{"label": _(label), "fieldname": "group", "fieldtype": fieldtype, "options": options, "width": 180}]
	if group_by == "Cashier":
		cols.append({"label": _("Cashier Name"), "fieldname": "cashier_name", "fieldtype": "Data", "width": 150})
	cols += [
		{"label": _("Shifts"), "fieldname": "shifts", "fieldtype": "Int", "width": 80},
		{"label": _("Number of Invoices"), "fieldname": "invoices", "fieldtype": "Int", "width": 110},
		{"label": _("Cancelled Invoices"), "fieldname": "cancelled", "fieldtype": "Int", "width": 110},
		{"label": _("Returns"), "fieldname": "returns", "fieldtype": "Int", "width": 90},
		{"label": _("Returns Amount"), "fieldname": "returns_amount", "fieldtype": "Currency", "width": 130},
		{"label": _("Total Amount (Grand Total)"), "fieldname": "total", "fieldtype": "Currency", "width": 140},
		{"label": _("Cash (net of change)"), "fieldname": "cash", "fieldtype": "Currency", "width": 130},
		{"label": _("Bank / QR"), "fieldname": "bank", "fieldtype": "Currency", "width": 130},
		{"label": _("Average Invoice Value"), "fieldname": "average", "fieldtype": "Currency", "width": 130},
	]
	return cols


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_cashiers(doctype, txt, searchfield, start, page_len, filters):
	"""Ô Cashier của report: chỉ thu ngân thuộc POS Profile user được xem (Applicable for Users + người từng mở ca), theo
	Branch / POS Profile đang lọc. Thay cho tìm User chung (POS MANAGER chỉ có Select trên User, không Read)."""
	if not (_is_admin() or "POS MANAGER" in frappe.get_roles()):
		return []
	f = frappe._dict(filters or {})
	try:
		profiles = list(_profiles_for(frappe._dict(branch=f.get("branch"), pos_profile=f.get("pos_profile"))))
	except frappe.PermissionError:
		frappe.clear_last_message()
		return []
	if not profiles:
		return []
	users = set(frappe.get_all("POS Profile User", filters={"parent": ["in", profiles], "parenttype": "POS Profile"}, pluck="user"))
	users |= set(frappe.get_all("POS Opening Entry", filters={"pos_profile": ["in", profiles], "docstatus": 1}, pluck="user"))
	users.discard(None)
	if not users:
		return []
	u = frappe.qb.DocType("User")
	like = f"%{txt or ''}%"
	return (
		frappe.qb.from_(u).select(u.name, u.full_name)
		.where(u.name.isin(sorted(users)) & (u.enabled == 1) & ((u.name.like(like)) | (u.full_name.like(like))))
		.orderby(u.full_name).limit(int(page_len or 20)).offset(int(start or 0))
		.run()
	)


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate(filters)
	rows, hourly_count, hourly_revenue = compute(filters)
	labels = [f"{h:02d}" for h in range(24)]
	chart = {
		"data": {"labels": labels, "datasets": [{"name": _("Invoices"), "values": hourly_count}]},
		"type": "bar",
		"colors": ["#5e64ff"],
	}
	n_inv = sum(r["invoices"] for r in rows)
	total = sum(r["total"] for r in rows)
	sales = sum(r["sales"] for r in rows)
	n_ret = sum(r["returns"] for r in rows)
	ret_amount = sum(r["returns_amount"] for r in rows)
	peak = max(range(24), key=lambda h: hourly_count[h]) if any(hourly_count) else None
	peak_rev = max(range(24), key=lambda h: hourly_revenue[h]) if any(hourly_revenue) else None
	summary = [
		{"label": _("Shifts"), "value": len(rows), "datatype": "Int"},
		{"label": _("Invoices"), "value": n_inv, "datatype": "Int"},
		{"label": _("Returns"), "value": f"{n_ret} / {frappe.format_value(ret_amount, {'fieldtype': 'Currency'})}", "datatype": "Data"},
		{"label": _("Total Amount"), "value": total, "datatype": "Currency"},
		{"label": _("Average Invoice Value"), "value": (sales / n_inv) if n_inv else 0, "datatype": "Currency"},
		{"label": _("Peak Hour (Invoices)"), "value": f"{peak:02d}:00 – {hourly_count[peak]}" if peak is not None else "—",
			"datatype": "Data"},
		{"label": _("Peak Hour (Revenue)"), "value": f"{peak_rev:02d}:00" if peak_rev is not None else "—", "datatype": "Data"},
	]
	if filters.group_by != GROUP_SHIFT:
		# Ô tóm tắt + biểu đồ theo giờ tính trên toàn bộ ca của bộ lọc (không phụ thuộc Group By).
		grouped = group_rows(rows, filters.group_by)
		data = grouped + [total_row(grouped, filters.group_by)] if grouped else grouped
		return get_group_columns(filters.group_by), data, None, chart, summary
	data = rows + [total_row(rows)] if rows else rows
	return get_columns(), data, None, chart, summary
