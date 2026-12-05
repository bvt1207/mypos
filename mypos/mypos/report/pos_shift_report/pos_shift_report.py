"""POS Shift Report — mỗi dòng một ca POS (POS Opening Entry), kèm số hóa đơn, tiền theo loại thanh toán, biểu đồ theo giờ (mypos 0.4.0).

Gắn hóa đơn vào ca — ĐÚNG như ERPNext đóng ca (`pos_closing_entry.build_invoice_query`, docs/rules/reports.md §5):
- Ca đã đóng (có POS Closing Entry đã submit): đúng danh sách `POS Closing Entry.pos_invoices` (vẫn đúng sau khi hóa đơn gộp thành Sales Invoice).
- Ca đang mở: POS Invoice cùng POS Profile, owner = Cashier của ca, docstatus 1, chưa gộp, Timestamp(posting_date, posting_time) trong
  [giờ mở ca, hiện tại].
- Không tính: đơn nháp; đơn trả hàng không đếm vào "Number of Invoices" nhưng có trong tổng tiền (số âm) như phiếu đóng ca.
- "Cancelled Invoices": POS Invoice docstatus 2 (nháp hủy hoặc đã thu rồi hủy) cùng POS Profile + owner, posting trong khoảng ca.
- Ca qua nửa đêm: so theo mốc thời gian đầy đủ, không theo ngày. Hóa đơn ngoài giờ ca: không thuộc ca nào.
Tiền (2026-12-05, hai cơ sở có nhãn): Sales (before returns) = tổng grand_total hóa đơn bán; Net Amount (after returns) = Sales +
Returns Amount (âm); Average Sale (before returns) = Sales / số hóa đơn bán. grand_total = sau CTKM + phụ thu, trước làm tròn. Cash = thanh toán loại Cash − change_amount (tiền thực thu);
Bank / QR = mọi loại khác (Bank, cả General / Phone nếu có).
Biểu đồ: số hóa đơn theo giờ 0-23 của posting_time (giờ site Asia/Ho_Chi_Minh). Doanh thu theo giờ ở report_summary (cùng một trục với số hóa đơn
thì cột không đọc được).
Group By (Shift mặc định | Day | Cashier | POS Profile | Branch): cộng dồn các dòng ca; ô tóm tắt + biểu đồ không đổi theo Group By.
Dòng Total cuối bảng (0.5.0, `total_row`): cộng cột số, Average tính lại; khớp ô tóm tắt (Invoices, Total Amount, Average, Returns).
Ô Cashier: Autocomplete, danh sách từ `cashier_options` (chỉ thu ngân của POS Profile được xem); cột Cashier kiểu Data (email) + Cashier
Name — không Link User vì POS MANAGER chỉ có Select trên User (Link làm client đọc bản ghi User -> lỗi quyền, 2026-12-05).
Giờ làm (2026-12-05): Duration / Hours / Check — xem khối "giờ làm" bên dưới.
Quyền: report chỉ POS MANAGER + System Manager. Không phải System Manager: chỉ POS Profile đọc được theo User Permission (frappe.get_list);
lọc Branch / POS Profile ngoài quyền -> lỗi quyền. Khoảng ngày tối đa MAX_DAYS.
"""

from collections import defaultdict
from datetime import timedelta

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
	"Cashier": ("cashier", "Cashier", "Data", None),  # Data (email), không Link User: Manager chỉ có Select trên User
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
		# Chứng từ trả (2026-12-05): đếm + số tiền riêng (âm). HAI cơ sở, có nhãn: Sales (before returns) = tổng hóa đơn bán,
		# Net Amount (after returns) = Sales + Returns Amount; Average Sale (before returns) = Sales / số hóa đơn bán. Cash là số ròng.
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
		start_m = _to_minute(s.start)
		end_m = _to_minute(s.end) if s.end else None
		minutes = int((end_m - start_m).total_seconds() // 60) if end_m else None
		running = int((_to_minute(now) - start_m).total_seconds() // 60) if not end_m else None
		rows.append({
			"opening": s.opening, "closing": s.closing, "pos_profile": s.pos_profile, "branch": s.branch,
			"cashier": s.user, "cashier_name": names.get(s.user), "start": s.start,
			"end": str(s.end) if s.end else _("Open"),
			"duration": fmt_minutes(minutes) if end_m else _("{0} (open)").format(fmt_minutes(max(running, 0))),
			"hours": round(minutes / 60, 2) if end_m else None,
			"minutes": minutes, "open_minutes": max(running, 0) if running is not None else None,
			"start_m": start_m, "end_m": end_m,
			"invoices": count, "cancelled": _cancelled_count(s), "returns": returns, "returns_amount": returns_amount,
			"sales": sales, "total": total, "cash": cash, "bank": bank,
			"average": (sales / count) if count else 0,
		})
	_mark_checks(rows, now)
	return rows, hourly_count, hourly_revenue


# ---------------------------------------------------------------- giờ làm (Duration / Hours / Check), 2026-12-05
# Giờ làm = thời lượng MỞ -> ĐÓNG ca POS (POS Opening Entry.period_start_date -> POS Closing Entry.period_end_date), chỉ phản ánh giờ
# của THU NGÂN mở ca. Giờ lưu trong DB là giờ site (Asia/Ho_Chi_Minh, không kèm múi) -> hiệu hai mốc đúng cả khi qua nửa đêm.
# Làm tròn: MỖI MỐC làm tròn tới phút gần nhất (>= 30 giây lên) rồi mới trừ -> tổng ca / hợp khoảng luôn khớp nhau theo phút.
# Ca đang mở: KHÔNG cộng vào giờ chốt (Hours trống, Check "Open"); số phút đang chạy chỉ ở "Duration (open)" + ô tóm tắt Open Shifts.
# Ca chồng giờ của cùng thu ngân (dữ liệu sửa tay / lùi ngày; ERPNext không cho một thu ngân mở 2 ca cùng lúc): đánh dấu "Overlap",
# dòng nhóm + Total cộng HỢP các khoảng của từng thu ngân -> không cộng trùng.
LONG_SHIFT_MINUTES = 12 * 60  # ca đóng dài hơn -> "Long" (quên đóng ca)
ZERO_SHIFT_MINUTES = 1  # ca đóng ngắn hơn -> "Zero"
CHECK_OPEN, CHECK_LONG, CHECK_ZERO, CHECK_OVERLAP = "Open", "Long", "Zero", "Overlap"


def _to_minute(dt):
	dt = get_datetime(dt)
	return (dt + timedelta(seconds=30)).replace(second=0, microsecond=0)


def fmt_minutes(minutes):
	minutes = int(minutes or 0)
	return f"{minutes // 60}h {minutes % 60:02d}m"


def _mark_checks(rows, now):
	"""Cột Check của từng ca: Open / Long / Zero / Overlap (nối bằng dấu phẩy)."""
	by_user = defaultdict(list)
	for r in rows:
		r["_flags"] = []
		if r["end_m"] is None:
			r["_flags"].append(CHECK_OPEN)
		elif r["minutes"] > LONG_SHIFT_MINUTES:
			r["_flags"].append(CHECK_LONG)
		elif r["minutes"] < ZERO_SHIFT_MINUTES:
			r["_flags"].append(CHECK_ZERO)
		by_user[r["cashier"]].append(r)
	now_m = _to_minute(now)
	for items in by_user.values():
		items.sort(key=lambda r: r["start_m"])
		for i, a in enumerate(items):
			a_end = a["end_m"] or now_m
			for b in items[i + 1:]:
				if b["start_m"] >= a_end:
					break
				for x in (a, b):
					if CHECK_OVERLAP not in x["_flags"]:
						x["_flags"].append(CHECK_OVERLAP)
	for r in rows:
		r["check"] = ", ".join(r.pop("_flags"))


def closed_minutes(shift_rows):
	"""Tổng phút đã chốt (ca đã đóng) = tổng theo từng thu ngân của HỢP các khoảng [mở, đóng] -> không cộng trùng ca chồng giờ."""
	by_user = defaultdict(list)
	for r in shift_rows:
		if r.get("end_m") is not None:
			by_user[r["cashier"]].append((r["start_m"], r["end_m"]))
	total = 0
	for ivs in by_user.values():
		ivs.sort()
		cur_s, cur_e = ivs[0]
		for s, e in ivs[1:]:
			if s <= cur_e:
				cur_e = max(cur_e, e)
			else:
				total += int((cur_e - cur_s).total_seconds() // 60)
				cur_s, cur_e = s, e
		total += int((cur_e - cur_s).total_seconds() // 60)
	return total


def _check_summary(shift_rows):
	counts = defaultdict(int)
	for r in shift_rows:
		for f in filter(None, (x.strip() for x in (r.get("check") or "").split(","))):
			counts[f] += 1
	return ", ".join(f"{k} {counts[k]}" for k in (CHECK_OPEN, CHECK_LONG, CHECK_ZERO, CHECK_OVERLAP) if counts.get(k))


def _hours_fields(shift_rows):
	minutes = closed_minutes(shift_rows)
	return {"minutes": minutes, "hours": round(minutes / 60, 2), "duration": fmt_minutes(minutes), "check": _check_summary(shift_rows)}


def _money_columns():
	return [
		{"label": _("Number of Invoices"), "fieldname": "invoices", "fieldtype": "Int", "width": 110},
		{"label": _("Cancelled Invoices"), "fieldname": "cancelled", "fieldtype": "Int", "width": 110},
		{"label": _("Sales (before returns)"), "fieldname": "sales", "fieldtype": "Currency", "width": 140},
		{"label": _("Returns"), "fieldname": "returns", "fieldtype": "Int", "width": 90},
		{"label": _("Returns Amount"), "fieldname": "returns_amount", "fieldtype": "Currency", "width": 130},
		{"label": _("Net Amount (after returns)"), "fieldname": "total", "fieldtype": "Currency", "width": 150},
		{"label": _("Cash (net of change)"), "fieldname": "cash", "fieldtype": "Currency", "width": 130},
		{"label": _("Bank / QR"), "fieldname": "bank", "fieldtype": "Currency", "width": 130},
		{"label": _("Average Sale (before returns)"), "fieldname": "average", "fieldtype": "Currency", "width": 150},
	]


def _hours_columns():
	return [
		{"label": _("Duration"), "fieldname": "duration", "fieldtype": "Data", "width": 120},
		{"label": _("Hours"), "fieldname": "hours", "fieldtype": "Float", "precision": 2, "width": 80},
		{"label": _("Check"), "fieldname": "check", "fieldtype": "Data", "width": 130},
	]


def get_columns():
	# Cashier = Data (email), không Link User: POS MANAGER chỉ có Select trên User; Link làm client đọc bản ghi User -> lỗi quyền.
	return [
		{"label": _("POS Opening Entry"), "fieldname": "opening", "fieldtype": "Link", "options": "POS Opening Entry", "width": 170},
		{"label": _("POS Closing Entry"), "fieldname": "closing", "fieldtype": "Link", "options": "POS Closing Entry", "width": 170},
		{"label": _("POS Profile"), "fieldname": "pos_profile", "fieldtype": "Link", "options": "POS Profile", "width": 170},
		{"label": _("Branch"), "fieldname": "branch", "fieldtype": "Link", "options": "Branch", "width": 150},
		{"label": _("Cashier"), "fieldname": "cashier", "fieldtype": "Data", "width": 190},
		{"label": _("Cashier Name"), "fieldname": "cashier_name", "fieldtype": "Data", "width": 150},
		{"label": _("Start Time"), "fieldname": "start", "fieldtype": "Datetime", "width": 160},
		{"label": _("End Time"), "fieldname": "end", "fieldtype": "Data", "width": 160},
	] + _hours_columns() + _money_columns()


def group_rows(rows, group_by):
	"""Cộng dồn dòng ca theo nhóm (Day = ngày mở ca). Average = Sales / số hóa đơn của nhóm. Giờ làm = hợp khoảng theo thu ngân."""
	key, _label, _ft, _opt = GROUPS[group_by]
	acc, members = {}, defaultdict(list)
	for r in rows:
		k = r["start"].date() if key == "day" else r.get(key)
		g = acc.setdefault(k, {"group": k, "cashier_name": r.get("cashier_name") if key == "cashier" else None,
			"shifts": 0, "invoices": 0, "cancelled": 0, "returns": 0, "returns_amount": 0.0, "sales": 0.0, "total": 0.0,
			"cash": 0.0, "bank": 0.0})
		g["shifts"] += 1
		for f in ("invoices", "cancelled", "returns", "returns_amount", "sales", "total", "cash", "bank"):
			g[f] += r[f]
		members[k].append(r)
	out = sorted(acc.values(), key=lambda g: str(g["group"] or ""))
	for g in out:
		g["average"] = (g["sales"] / g["invoices"]) if g["invoices"] else 0
		g.update(_hours_fields(members[g["group"]]))
	return out


TOTAL_FIELDS = ("invoices", "cancelled", "returns", "returns_amount", "sales", "total", "cash", "bank")


def total_row(rows, group_by=GROUP_SHIFT, shift_rows=None):
	"""Dòng Total cuối bảng (0.5.0). Cộng các cột số; Average Sale TÍNH LẠI = tổng bán / tổng số hóa đơn (không cộng các
	giá trị trung bình); giờ làm = closed_minutes(mọi ca) (hợp khoảng theo thu ngân, ca đang mở không cộng); cột không cộng được để trống.
	Không dùng `add_total_row` của Frappe vì nó cộng cả cột Average (client `report_column_total` và Excel export, Frappe 16.61).
	Nhãn "Total" ở cột đầu (Shift: opening; nhóm: group), trừ Group By Day (cột Date: nhãn chỉ dựng ở formatter .js)."""
	row = {"is_total_row": 1}
	for f in TOTAL_FIELDS:
		row[f] = sum(r[f] for r in rows)
	row["average"] = (row["sales"] / row["invoices"]) if row["invoices"] else 0
	row.update(_hours_fields(shift_rows if shift_rows is not None else rows))
	if group_by == GROUP_SHIFT:
		row["opening"] = _("Total")
	else:
		row["shifts"] = sum(r["shifts"] for r in rows)
		row["group"] = None if group_by == "Day" else _("Total")
	return row


def get_group_columns(group_by):
	_key, label, fieldtype, options = GROUPS[group_by]
	cols = [{"label": _(label), "fieldname": "group", "fieldtype": fieldtype, "options": options, "width": 190}]
	if group_by == "Cashier":
		cols.append({"label": _("Cashier Name"), "fieldname": "cashier_name", "fieldtype": "Data", "width": 150})
	cols.append({"label": _("Shifts"), "fieldname": "shifts", "fieldtype": "Int", "width": 80})
	return cols + _hours_columns() + _money_columns()


def _cashier_users(branch=None, pos_profile=None):
	"""Thu ngân thuộc POS Profile user được xem (Applicable for Users + người từng mở ca), theo Branch / POS Profile đang lọc."""
	if not (_is_admin() or "POS MANAGER" in frappe.get_roles()):
		return []
	try:
		profiles = list(_profiles_for(frappe._dict(branch=branch, pos_profile=pos_profile)))
	except frappe.PermissionError:
		frappe.clear_last_message()
		return []
	if not profiles:
		return []
	users = set(frappe.get_all("POS Profile User", filters={"parent": ["in", profiles], "parenttype": "POS Profile"}, pluck="user"))
	users |= set(frappe.get_all("POS Opening Entry", filters={"pos_profile": ["in", profiles], "docstatus": 1}, pluck="user"))
	users.discard(None)
	return sorted(users)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_cashiers(doctype, txt, searchfield, start, page_len, filters):
	"""(Giữ cho tương thích) truy vấn Link kiểu cũ của ô Cashier. Ô Cashier hiện dùng `cashier_options` (Autocomplete)."""
	f = frappe._dict(filters or {})
	users = _cashier_users(f.get("branch"), f.get("pos_profile"))
	if not users:
		return []
	u = frappe.qb.DocType("User")
	like = f"%{txt or ''}%"
	return (
		frappe.qb.from_(u).select(u.name, u.full_name)
		.where(u.name.isin(users) & (u.enabled == 1) & ((u.name.like(like)) | (u.full_name.like(like))))
		.orderby(u.full_name).limit(int(page_len or 20)).offset(int(start or 0))
		.run()
	)


@frappe.whitelist()
def cashier_options(branch=None, pos_profile=None):
	"""Danh sách chọn của ô Cashier (Autocomplete, 2026-12-05): [{value: email, label: "Tên đầy đủ (email)"}], chỉ thu ngân của
	POS Profile / Branch user được xem. Đọc User bằng truy vấn server (không cần quyền Read User ở client)."""
	users = _cashier_users(branch, pos_profile)
	if not users:
		return []
	u = frappe.qb.DocType("User")
	rows = frappe.qb.from_(u).select(u.name, u.full_name).where(u.name.isin(users) & (u.enabled == 1)).orderby(u.full_name).run()
	return [{"value": name, "label": f"{full or name} ({name})"} for name, full in rows]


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
	tot = total_row(rows, GROUP_SHIFT, rows) if rows else {**{f: 0 for f in TOTAL_FIELDS}, "average": 0, "minutes": 0, "hours": 0.0}
	open_rows = [r for r in rows if r.get("end_m") is None]
	open_min = sum(r.get("open_minutes") or 0 for r in open_rows)
	peak = max(range(24), key=lambda h: hourly_count[h]) if any(hourly_count) else None
	peak_rev = max(range(24), key=lambda h: hourly_revenue[h]) if any(hourly_revenue) else None
	summary = [
		{"label": _("Shifts"), "value": len(rows), "datatype": "Int"},
		{"label": _("Invoices"), "value": tot["invoices"], "datatype": "Int"},
		{"label": _("Sales (before returns)"), "value": tot["sales"], "datatype": "Currency"},
		{"label": _("Returns"), "value": f"{tot['returns']} / {frappe.format_value(tot['returns_amount'], {'fieldtype': 'Currency'})}",
			"datatype": "Data"},
		{"label": _("Net Amount (after returns)"), "value": tot["total"], "datatype": "Currency"},
		{"label": _("Average Sale (before returns)"), "value": tot["average"], "datatype": "Currency"},
		{"label": _("Total Hours"), "value": tot["hours"], "datatype": "Float"},
		{"label": _("Open Shifts"), "value": f"{len(open_rows)} / {fmt_minutes(open_min)} running" if open_rows else "0",
			"datatype": "Data", "indicator": "Orange" if open_rows else None},
		{"label": _("Peak Hour (Invoices)"), "value": f"{peak:02d}:00 – {hourly_count[peak]}" if peak is not None else "—",
			"datatype": "Data"},
		{"label": _("Peak Hour (Revenue)"), "value": f"{peak_rev:02d}:00" if peak_rev is not None else "—", "datatype": "Data"},
	]
	if filters.group_by != GROUP_SHIFT:
		# Ô tóm tắt + biểu đồ theo giờ tính trên toàn bộ ca của bộ lọc (không phụ thuộc Group By).
		grouped = group_rows(rows, filters.group_by)
		data = grouped + [total_row(grouped, filters.group_by, rows)] if grouped else grouped
		return get_group_columns(filters.group_by), data, None, chart, summary
	data = rows + [tot] if rows else rows
	return get_columns(), data, None, chart, summary
