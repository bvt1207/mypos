def check_pos_shift_report():
	"""POS Shift Report (mypos 0.4.0, docs/rules/reports.md §5). Tự dựng dữ liệu 2 chi nhánh thử, dọn trong finally.

	    bench --site <site> execute mypos.selfcheck.pos_shift_report_check.check_pos_shift_report

	Dữ liệu: quán thử A, B (test_shop, không mở ca sẵn).
	  A1 = ca ĐÃ ĐÓNG của Administrator: mở hôm qua 07:00, 3 hóa đơn tiền mặt (posting hôm qua 08:15 / 12:30 / 19:45), đóng ca thật bằng
	       POS Closing Entry (ERPNext gộp thành Sales Invoice).
	  A2 = ca ĐANG MỞ của Administrator: 1 hóa đơn tiền mặt, 1 hóa đơn chuyển khoản (mode Bank của quán), 1 đơn nháp bị hủy,
	       1 hóa đơn tiền mặt bị trả toàn bộ (0.5.0: cột Returns / Returns Amount, Total / Cash ròng).
	  B  = ca ĐANG MỞ của thu ngân tạm: 2 hóa đơn tiền mặt.
	  User tạm: Manager A, Manager B (POS MANAGER + User Permission Branch + POS Profile như seed), System Manager, thu ngân B, Kitchen.
	S1 System Manager lọc Branch A: đúng 2 ca; A1 đóng (có Closing, End khác "Open"), 3 hóa đơn, tổng / Cash đúng, Bank 0;
	   A2 mở ("Open"), 2 hóa đơn, 1 hủy, Cash = Bank = 1 hóa đơn; trung bình = tổng / số hóa đơn.
	S2 lọc Shift Status Closed / Open, POS Profile, Cashier; Branch B: 1 ca, 2 hóa đơn.
	S3 biểu đồ theo giờ (posting_time) khớp giờ các hóa đơn của A; report_summary có giờ cao điểm.
	S5 Group By (Day / Cashier / POS Profile / Branch): tổng các nhóm = tổng theo ca; System Manager thấy nhóm A + B, Manager A không thấy B;
	   ô tóm tắt + biểu đồ vẫn có.
	S8 giờ làm (2026-12-05): ca thô 40 ngày trước — ca thường 8h30, ca qua nửa đêm, ca 25h (Long), ca 0 phút (Zero), ca chồng giờ
	   (Overlap, hợp khoảng không cộng trùng), ca đang mở (Open, không cộng); Total / Group By Cashier / Day / POS Profile / Branch đúng
	   số phút; ô tóm tắt Total Hours / Open Shifts; cột không Link User; cashier_options theo chi nhánh; Manager A lọc Cashier không lỗi.
	S7 dòng Total (0.5.0): 5 chế độ Group By x bộ lọc, cộng đúng, Average tính lại, khớp ô tóm tắt, cột không cộng được để trống.
	S6 quyền User: PERMS chỉ Select; Manager A không đọc / sửa được bản ghi User chi nhánh khác; ô Cashier (get_cashiers) chỉ thu ngân chi nhánh
	   mình; WARN nếu danh sách / ô Link User chung lộ tên user chi nhánh khác (Select mặc định của role Desk User trong Frappe).
	S4 quyền: Manager A chỉ thấy ca của A, lọc Branch / POS Profile của B -> lỗi quyền; Manager B ngược lại; Cashier / Kitchen không mở được;
	   khoảng ngày > 92 ngày -> lỗi.
	"""
	import time
	import traceback
	from collections import Counter, defaultdict

	import frappe
	from frappe.utils import add_days, flt, get_datetime, now_datetime, nowdate

	from mypos.mypos.api import pos_api as P
	from mypos.selfcheck.test_shop import zz_test_shop

	REPORT = "POS Shift Report"
	PREFIX = "zz.test.shift"
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	results, users_made, shops, closings, raw_rows = [], [], [], [], []

	def ok(cond, label, detail=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {label}" + (f" — {detail}" if detail and not cond else ""))

	def crc():
		frappe.local.request_cache = defaultdict(dict)

	def retry(fn, *args, **kwargs):
		for attempt in range(3):
			try:
				res = fn(*args, **kwargs)
				frappe.db.commit()
				return res
			except DEADLOCK:
				frappe.db.rollback()
				if attempt == 2:
					raise
				time.sleep(1)

	def as_user(user, fn):
		frappe.set_user(user)
		crc()
		try:
			return fn()
		finally:
			frappe.set_user("Administrator")
			crc()

	def mkuser(label, roles):
		email = f"{PREFIX}.{label}.{frappe.generate_hash(length=5).lower()}@example.com"
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
			"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles]})
		u.flags.no_welcome_mail = True
		u.insert(ignore_permissions=True)
		users_made.append(email)
		return email

	def run(user, filters):
		from frappe.desk.query_report import run as qr_run

		return as_user(user, lambda: qr_run(REPORT, filters=filters, ignore_prepared_report=True))

	def rows_of(res):
		return [r for r in res.get("result") or [] if isinstance(r, dict) and r.get("opening") and not r.get("is_total_row")]

	def total_of(res):
		tot = [r for r in res.get("result") or [] if isinstance(r, dict) and r.get("is_total_row")]
		return tot

	def opening(profile, user, start, mop):
		doc = frappe.get_doc({"doctype": "POS Opening Entry", "period_start_date": start, "posting_date": get_datetime(start).date(),
			"company": company, "pos_profile": profile, "user": user,
			"balance_details": [{"mode_of_payment": mop, "opening_amount": 0}]})
		doc.insert(ignore_permissions=True)
		doc.submit()
		frappe.db.commit()
		return doc.name

	def sell(shop, user, pay="cash"):
		def _f():
			r = P.create_draft_order([{"item_code": shop["item"], "qty": 1, "options": []}], "Take Away", customer_name=shop["walk_in"],
				mode_of_payment=shop["mop_cash"], branch_name=shop["branch"], price_list=shop["price_list"])
			if pay == "cash":
				P.pay_cash(r["invoice_name"])
			elif pay == "bank":
				inv = frappe.get_doc("POS Invoice", r["invoice_name"])
				inv.set("payments", [{"mode_of_payment": shop["mop_bank"], "amount": inv.rounded_total or inv.grand_total}])
				inv.save(ignore_permissions=True)
				inv.submit()
			return r["invoice_name"]

		name = as_user(user, _f)
		frappe.db.commit()
		return name

	frappe.set_user("Administrator")
	for _k in ("A", "B"):
		s = zz_test_shop("create", open_shift=False)
		if not s.get("ok"):
			for done in shops:
				zz_test_shop("drop", done["tag"])
			print(f"SKIP: {s.get('reason')}")
			print("KẾT QUẢ: SKIP")
			return None
		shops.append(s)
	A, B = shops
	company = A["company"]
	try:
		cashier_b = mkuser("cashierb", ["POS CASHIER"])
		prof_b = frappe.get_doc("POS Profile", B["pos_profile"])
		prof_b.append("applicable_for_users", {"user": cashier_b, "default": 1})
		prof_b.save(ignore_permissions=True)
		frappe.db.commit()

		# A1: ca đã đóng "hôm qua". ERPNext 16.61 không cho bán trong ca mở từ ngày trước ("POS Opening Entry ... is outdated",
		# sales_invoice.validate_pos_opening_entry) -> mở ca + bán LÚC NÀY, rồi mới lùi giờ mở ca + giờ hóa đơn về hôm qua, rồi đóng ca.
		yday = add_days(nowdate(), -1)
		a1 = opening(A["pos_profile"], "Administrator", now_datetime(), A["mop_cash"])
		a1_inv = [sell(A, "Administrator") for _i in range(3)]
		frappe.db.set_value("POS Opening Entry", a1, {"period_start_date": get_datetime(f"{yday} 07:00:00"), "posting_date": yday},
			update_modified=False)
		for n, hhmm in zip(a1_inv, ("08:15:00", "12:30:00", "19:45:00")):
			frappe.db.set_value("POS Invoice", n, {"posting_date": yday, "posting_time": hhmm,
				"custom_kitchen_status": "Đã hoàn thành"}, update_modified=False)
		frappe.db.commit()
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening

		ce = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", a1))
		ce.insert(ignore_permissions=True)
		ce.submit()
		closings.append(ce.name)
		frappe.db.commit()

		# A2: ca đang mở (tiền mặt, chuyển khoản, 1 đơn hủy)
		a2 = opening(A["pos_profile"], "Administrator", now_datetime(), A["mop_cash"])
		a2_cash = sell(A, "Administrator", "cash")
		a2_bank = sell(A, "Administrator", "bank")
		# 0.5.0: 1 hóa đơn tiền mặt bị trả toàn bộ (chứng từ trả tiền mặt âm) -> Returns 1, Total / Cash ròng.
		a2_ret = sell(A, "Administrator", "cash")
		from mypos.mypos.api.return_api import create_return

		row = frappe.get_all("POS Invoice Item", filters={"parent": a2_ret}, pluck="name")[0]
		create_return(a2_ret, [{"row": row, "qty": 1}], "ZZTEST trả hàng", frappe.generate_hash(length=20), "Administrator")
		frappe.db.commit()
		draft = as_user("Administrator", lambda: P.create_draft_order([{"item_code": A["item"], "qty": 1, "options": []}], "Take Away",
			customer_name=A["walk_in"], mode_of_payment=A["mop_cash"], branch_name=A["branch"], price_list=A["price_list"]))["invoice_name"]
		P.cancel_draft_order(draft, reason="Đặt nhầm")
		frappe.db.commit()

		# B: ca đang mở của thu ngân tạm
		b1 = opening(B["pos_profile"], cashier_b, now_datetime(), B["mop_cash"])
		b_inv = [sell(B, cashier_b), sell(B, cashier_b)]

		# user tạm
		mgr = {}
		for k, s in (("A", A), ("B", B)):
			u = mkuser(f"mgr{k.lower()}", ["POS MANAGER"])
			for allow, val in (("Branch", s["branch"]), ("POS Profile", s["pos_profile"])):
				frappe.get_doc({"doctype": "User Permission", "user": u, "allow": allow, "for_value": val,
					"apply_to_all_doctypes": 1}).insert(ignore_permissions=True)
			mgr[k] = u
		sysmgr = mkuser("sysmgr", ["System Manager"])
		kitchen = mkuser("kitchen", ["POS KITCHEN"])
		frappe.db.commit()
		for u in users_made:
			frappe.clear_cache(user=u)

		def gt(names):
			return sum(flt(frappe.db.get_value("POS Invoice", n, "grand_total")) for n in names)

		D = {"from_date": yday, "to_date": nowdate()}
		# S1
		res = run(sysmgr, {**D, "branch": A["branch"]})
		rows = {r["opening"]: r for r in rows_of(res)}
		ok(set(rows) == {a1, a2}, "S1 Branch A: đúng 2 ca (A1, A2)", str(sorted(rows)))
		r1, r2 = rows.get(a1, {}), rows.get(a2, {})
		ok(r1.get("closing") == ce.name and r1.get("end") not in ("Open", None, ""), "S1 A1 đã đóng: có POS Closing Entry, có End Time",
			f"{r1.get('closing')} / {r1.get('end')}")
		ok(r1.get("invoices") == 3 and round(flt(r1.get("total"))) == round(gt(a1_inv)) and round(flt(r1.get("cash"))) == round(gt(a1_inv))
			and flt(r1.get("bank")) == 0, f"S1 A1: 3 hóa đơn, tổng = Cash = {gt(a1_inv):,.0f}, Bank 0",
			f"{r1.get('invoices')} / {r1.get('total')} / {r1.get('cash')} / {r1.get('bank')}")
		ok(not r2.get("closing") and r2.get("end") == "Open", "S1 A2 đang mở: End Time = Open", str(r2.get("end")))
		ok(r2.get("invoices") == 3 and r2.get("cancelled") == 1 and round(flt(r2.get("cash"))) == round(gt([a2_cash]))
			and round(flt(r2.get("bank"))) == round(gt([a2_bank])) and round(flt(r2.get("total"))) == round(gt([a2_cash, a2_bank])),
			"S1 A2: 3 hóa đơn bán (chứng từ trả không đếm), 1 hủy, Cash / Total ròng sau trả, Bank / QR = hóa đơn chuyển khoản",
			f"{r2.get('invoices')} / {r2.get('cancelled')} / {r2.get('cash')} / {r2.get('bank')} / {r2.get('total')}")
		ok(r2.get("returns") == 1 and round(flt(r2.get("returns_amount"))) == -round(gt([a2_ret]))
			and round(flt(r2.get("average"))) == round(gt([a2_cash, a2_bank, a2_ret]) / 3),
			"S1 A2: cột Returns = 1 chứng từ, Returns Amount = -tiền hoàn; Average theo hóa đơn bán",
			f"{r2.get('returns')} / {r2.get('returns_amount')} / {r2.get('average')}")
		ok(r1 and round(flt(r1.get("average"))) == round(gt(a1_inv) / 3), "S1 A1: Average = tổng / số hóa đơn")
		ok(r1.get("cashier_name") and r1.get("branch") == A["branch"], "S1 có tên Cashier + Branch")

		# S2
		res = run(sysmgr, {**D, "pos_profile": A["pos_profile"], "shift_status": "Closed"})
		ok([r["opening"] for r in rows_of(res)] == [a1], "S2 Shift Status = Closed -> chỉ A1")
		res = run(sysmgr, {**D, "pos_profile": A["pos_profile"], "shift_status": "Open"})
		ok([r["opening"] for r in rows_of(res)] == [a2], "S2 Shift Status = Open -> chỉ A2")
		res = run(sysmgr, {**D, "branch": B["branch"]})
		rb = rows_of(res)
		ok([r["opening"] for r in rb] == [b1] and rb[0]["invoices"] == 2 and round(flt(rb[0]["total"])) == round(gt(b_inv)),
			"S2 Branch B: 1 ca, 2 hóa đơn, tổng đúng", str([(r["opening"], r["invoices"], r["total"]) for r in rb]))
		res = run(sysmgr, {**D, "branch": B["branch"], "cashier": "Administrator"})
		ok(rows_of(res) == [], "S2 lọc Cashier = Administrator ở Branch B -> 0 ca")

		# S3 biểu đồ theo giờ (posting_time) của chi nhánh A
		res = run(sysmgr, {**D, "branch": A["branch"]})
		want = Counter()
		for n in a1_inv + [a2_cash, a2_bank, a2_ret]:
			t = frappe.db.get_value("POS Invoice", n, "posting_time")
			want[int(t.total_seconds() // 3600) % 24 if hasattr(t, "total_seconds") else t.hour] += 1
		got = (res.get("chart") or {}).get("data", {}).get("datasets", [{}])[0].get("values") or []
		ok(len(got) == 24 and all(got[h] == want.get(h, 0) for h in range(24)), "S3 biểu đồ: số hóa đơn theo giờ đúng",
			f"thực tế {[(h, v) for h, v in enumerate(got) if v]} / mong đợi {sorted(want.items())}")
		labels = [s.get("label") for s in res.get("report_summary") or []]
		ok("Peak Hour (Invoices)" in labels and "Peak Hour (Revenue)" in labels, "S3 report_summary có giờ cao điểm", str(labels))

		# S4 quyền
		for me, other, mine, theirs in (("A", "B", {a1, a2}, {b1}), ("B", "A", {b1}, {a1, a2})):
			seen = {r["opening"] for r in rows_of(run(mgr[me], D))}
			ok(mine <= seen and not (theirs & seen), f"S4 Manager {me}: thấy ca của {me}, không thấy ca của {other}", str(sorted(seen)))
			o = B if other == "B" else A
			for key in ("branch", "pos_profile"):
				try:
					leak = {r["opening"] for r in rows_of(run(mgr[me], {**D, key: o[key]}))} & theirs
					ok(False, f"S4 Manager {me} lọc {key} của {other} phải bị chặn", f"lộ {leak}")
				except frappe.PermissionError:
					frappe.clear_last_message()
					ok(True, f"S4 Manager {me} lọc {key} của {other} -> lỗi quyền")
		for label, u in (("Cashier", cashier_b), ("Kitchen", kitchen)):
			try:
				run(u, D)
				ok(False, f"S4 {label} KHÔNG được mở report")
			except frappe.PermissionError:
				frappe.clear_last_message()
				ok(True, f"S4 {label} không mở được report")
		try:
			run(sysmgr, {"from_date": add_days(nowdate(), -200), "to_date": nowdate()})
			ok(False, "S4 khoảng ngày > 92 ngày phải lỗi")
		except frappe.ValidationError:
			frappe.clear_last_message()
			ok(True, "S4 khoảng ngày > 92 ngày -> lỗi")

		# S5 Group By: tổng các nhóm = tổng theo ca (cùng bộ lọc); System Manager thấy nhóm A + B; Manager A không thấy nhóm của B
		FIELDS = ("invoices", "cancelled", "returns", "returns_amount", "total", "cash", "bank")

		def sums(rows, with_shifts=False):
			out = {f: round(sum(flt(r.get(f)) for r in rows), 2) for f in FIELDS}
			out["shifts"] = sum(int(r.get("shifts") or 0) for r in rows) if with_shifts else len(rows)
			return out

		marks = {"POS Profile": (A["pos_profile"], B["pos_profile"]), "Branch": (A["branch"], B["branch"]),
			"Cashier": ("Administrator", cashier_b)}
		for who, label in ((sysmgr, "System Manager"), (mgr["A"], "Manager A")):
			base = rows_of(run(who, D))
			for gb in ("Day", "Cashier", "POS Profile", "Branch"):
				res = run(who, {**D, "group_by": gb})
				grows = [r for r in res.get("result") or [] if isinstance(r, dict) and r.get("group") not in (None, "")
					and not r.get("is_total_row")]
				ok(grows and sums(grows, True) == sums(base), f"S5 {label} Group By {gb}: tổng các nhóm = tổng theo ca",
					f"nhóm {sums(grows, True)} / ca {sums(base)}")
				ok(len(res.get("report_summary") or []) == 10 and res.get("chart"), f"S5 {label} Group By {gb}: còn ô tóm tắt + biểu đồ")
				if gb in marks:
					groups = {str(r["group"]) for r in grows}
					a_mark, b_mark = marks[gb]
					if label == "System Manager":
						ok(a_mark in groups and b_mark in groups, f"S5 System Manager Group By {gb}: có nhóm A và B", str(sorted(groups)))
					else:
						ok(a_mark in groups and b_mark not in groups, f"S5 Manager A Group By {gb}: có nhóm A, không có nhóm B",
							str(sorted(groups)))

		# S7 dòng Total (0.5.0): mỗi chế độ Group By + bộ lọc (Branch, Cashier, Manager A): đúng 1 dòng cuối, cộng cột số, Average tính lại,
		# khớp ô tóm tắt; ca / thời gian để trống; bảng rỗng -> không có dòng Total.
		def summary_of(res, label):
			return next((x.get("value") for x in res.get("report_summary") or [] if x.get("label") == label), None)

		cases = [(sysmgr, "System Manager", D), (sysmgr, "System Manager lọc Branch A", {**D, "branch": A["branch"]}),
			(sysmgr, "System Manager lọc Cashier B", {**D, "cashier": cashier_b}), (mgr["A"], "Manager A", D)]
		for who, label, flt_ in cases:
			for gb in ("Shift", "Day", "Cashier", "POS Profile", "Branch"):
				res = run(who, {**flt_, "group_by": gb})
				result = [r for r in res.get("result") or [] if isinstance(r, dict)]
				body = [r for r in result if not r.get("is_total_row")]
				tot = total_of(res)
				good = len(tot) == 1 and result and result[-1] is tot[0]
				t = tot[0] if tot else {}
				exp = sums(body, gb != "Shift")
				got = {f: round(flt(t.get(f)), 2) for f in FIELDS}
				got["shifts"] = int(t.get("shifts") or 0) if gb != "Shift" else len(body)
				sales = sum(flt(r.get("sales")) for r in body)
				avg_ok = round(flt(t.get("average")), 2) == round(sales / exp["invoices"], 2) if exp["invoices"] else not flt(t.get("average"))
				ok(good and got == exp and avg_ok, f"S7 {label} Group By {gb}: 1 dòng Total cuối, cộng đúng, Average = tổng bán / số hóa đơn",
					f"Total {got} avg {t.get('average')} / mong đợi {exp} avg {sales}/{exp['invoices']}")
				ok(int(summary_of(res, "Invoices") or 0) == int(t.get("invoices") or 0)
					and round(flt(summary_of(res, "Net Amount (after returns)"))) == round(flt(t.get("total")))
					and round(flt(summary_of(res, "Sales (before returns)"))) == round(flt(t.get("sales")))
					and flt(summary_of(res, "Total Hours")) == flt(t.get("hours"))
					and round(flt(summary_of(res, "Average Sale (before returns)"))) == round(flt(t.get("average"))),
					f"S7 {label} Group By {gb}: Total khớp ô tóm tắt (Invoices, Sales, Net Amount, Average, Total Hours)")
				blank = ("closing", "pos_profile", "branch", "cashier", "start", "end") if gb == "Shift" else ("cashier_name",)
				ok(all(not t.get(f) for f in blank) and (t.get("opening") == "Total" if gb == "Shift" else
					(t.get("group") in (None, "") if gb == "Day" else t.get("group") == "Total")),
					f"S7 {label} Group By {gb}: nhãn Total ở cột đầu, cột không cộng được để trống", str({f: t.get(f) for f in blank}))
		res = run(sysmgr, {**D, "branch": B["branch"], "cashier": "Administrator"})
		ok(not total_of(res) and not (res.get("result") or []), "S7 bảng rỗng -> không có dòng Total")

		# S6 quyền User: POS MANAGER chỉ Select (không Read / ghi); ô Cashier (get_cashiers) chỉ thu ngân của chi nhánh mình
		from mypos.mypos.report.pos_shift_report.pos_shift_report import get_cashiers

		# Frappe 16.61 cho role "Desk User" (mọi System User) Select trên User sẵn -> danh sách tên user luôn hiện; chặn thật ở CẤP BẢN GHI.
		row = frappe.db.get_value("Custom DocPerm", {"parent": "User", "role": "POS MANAGER", "permlevel": 0},
			["select", "read", "write", "create", "delete"], as_dict=True) or {}
		ok(row.get("select") and not any(row.get(p) for p in ("read", "write", "create", "delete")),
			"S6 PERMS POS MANAGER trên User: chỉ Select (không Read / Write / Create / Delete)", str(row))

		def doc_perm(u, ptype, name):
			return as_user(u, lambda: bool(frappe.has_permission("User", ptype, doc=name)))

		ok(not doc_perm(mgr["A"], "read", cashier_b) and not doc_perm(mgr["A"], "write", cashier_b),
			"S6 Manager A không đọc / sửa được bản ghi User của chi nhánh khác")

		def list_users():
			try:
				return frappe.get_list("User", pluck="name", limit_page_length=0)
			except frappe.PermissionError:
				frappe.clear_last_message()
				return []

		listed = as_user(mgr["A"], list_users)
		if cashier_b in listed:
			print(f"WARN S6 danh sách /app/user: Manager A thấy {len(listed)} tên user, gồm chi nhánh khác (quyền Select mặc định của "
				"role Desk User trong Frappe; chỉ tên, không mở được chi tiết) — docs/rules/reports.md §5")
		cash_a = {r[0] for r in as_user(mgr["A"], lambda: get_cashiers("User", "", "name", 0, 100, {}))}
		cash_b = {r[0] for r in as_user(mgr["B"], lambda: get_cashiers("User", "", "name", 0, 100, {}))}
		ok(cashier_b not in cash_a and cashier_b in cash_b, "S6 ô Cashier: Manager A không thấy thu ngân B, Manager B thấy",
			f"A {sorted(cash_a)} / B {sorted(cash_b)}")
		cross = as_user(mgr["A"], lambda: get_cashiers("User", "", "name", 0, 100, {"branch": B["branch"]}))
		ok(not cross, "S6 ô Cashier: Manager A lọc Branch B -> rỗng", str(cross))

		def generic_search():
			from frappe.desk.search import search_link

			try:
				return [r.get("value") if isinstance(r, dict) else r[0] for r in search_link("User", "", page_length=100) or []]
			except frappe.PermissionError:
				frappe.clear_last_message()
				return []

		seen = as_user(mgr["A"], generic_search)
		if cashier_b in seen:
			print(f"WARN S6 ô Link User chung (search_link, ở các form khác): Manager A thấy được {len(seen)} user, gồm user chi nhánh khác "
				"(chỉ tên + email; không có SĐT / IP / roles vì không có Read) — docs/rules/reports.md §5")
		else:
			print(f"INFO S6 ô Link User chung: Manager A thấy {len(seen)} user, không có thu ngân chi nhánh B")

		# S8 giờ làm + Check + ô Cashier (2026-12-05). Ca thô (db_insert, KHÔNG commit -> rollback ở finally) trong khoảng ngày cũ
		# (40 ngày trước) để không lẫn với S1-S7. Mốc làm tròn tới phút (>= 30 giây lên) rồi mới trừ.
		from mypos.mypos.report.pos_shift_report.pos_shift_report import cashier_options

		c1 = mkuser("hrs1", ["POS CASHIER"])
		c2 = mkuser("hrs2", ["POS CASHIER"])
		d0, d1 = add_days(nowdate(), -40), add_days(nowdate(), -39)

		def raw_shift(user, start, end):
			name = f"ZZTEST-HRS-{frappe.generate_hash(length=8)}"
			frappe.get_doc({"doctype": "POS Opening Entry", "name": name, "docstatus": 1, "status": "Closed" if end else "Open",
				"pos_profile": A["pos_profile"], "user": user, "company": company, "period_start_date": get_datetime(start),
				"posting_date": get_datetime(start).date()}).db_insert()
			raw_rows.append(("POS Opening Entry", name))
			if end:
				ce_n = f"ZZTEST-HRC-{frappe.generate_hash(length=8)}"
				frappe.get_doc({"doctype": "POS Closing Entry", "name": ce_n, "docstatus": 1, "pos_opening_entry": name,
					"pos_profile": A["pos_profile"], "user": user, "company": company, "period_start_date": get_datetime(start),
					"period_end_date": get_datetime(end), "posting_date": get_datetime(end).date()}).db_insert()
				raw_rows.append(("POS Closing Entry", ce_n))
				frappe.db.set_value("POS Opening Entry", name, "pos_closing_entry", ce_n, update_modified=False)
			return name

		h1 = raw_shift(c1, f"{d0} 07:00:00", f"{d0} 15:30:20")  # 8h 30m (15:30:20 -> 15:30)
		h2 = raw_shift(c1, f"{d0} 22:00:40", f"{d1} 06:15:10")  # qua nửa đêm: 22:01 -> 06:15 = 8h 14m; chồng với h5
		h3 = raw_shift(c2, f"{d0} 08:00:00", f"{d1} 09:00:00")  # 25h -> Long
		h4 = raw_shift(c2, f"{d1} 10:00:00", f"{d1} 10:00:20")  # 0 phút -> Zero
		h5 = raw_shift(c1, f"{d1} 05:00:00", f"{d1} 07:00:00")  # 2h, chồng 05:00-06:15 với h2 -> Overlap
		h6 = raw_shift(c2, f"{d1} 12:00:00", None)  # đang mở -> Open, không cộng giờ chốt
		HF = {"from_date": d0, "to_date": d1, "pos_profile": A["pos_profile"]}
		res = run(sysmgr, HF)
		srows = {r["opening"]: r for r in rows_of(res)}
		ok(set(srows) == {h1, h2, h3, h4, h5, h6}, "S8 6 ca thô trong kỳ lọc", str(sorted(srows)))
		exp = {h1: (8.5, "8h 30m", ""), h2: (8.23, "8h 14m", "Overlap"), h3: (25.0, "25h 00m", "Long"), h4: (0.0, "0h 00m", "Zero"),
			h5: (2.0, "2h 00m", "Overlap")}
		for n, (hrs, dur, chk) in exp.items():
			r = srows.get(n) or {}
			ok(r.get("hours") == hrs and r.get("duration") == dur and (r.get("check") or "") == chk,
				f"S8 ca {dur} ({chk or 'bình thường'}): Hours {hrs}, Duration {dur}, Check '{chk}'",
				f"{r.get('hours')} / {r.get('duration')} / {r.get('check')!r}")
		r6 = srows.get(h6) or {}
		ok(r6.get("hours") is None and r6.get("check") == "Open" and "(open)" in (r6.get("duration") or "") and r6.get("end") == "Open",
			"S8 ca đang mở: Hours trống, Check 'Open', Duration '(open)'", str({k: r6.get(k) for k in ("hours", "check", "duration", "end")}))
		# c1 hợp khoảng: 510 + (22:01 -> 07:00 = 539) = 1049; c2: 1500 + 0 = 1500; Total 2549 phút = 42.48 giờ (ca mở không cộng)
		tot = (total_of(res) or [{}])[0]
		ok(tot.get("minutes") == 2549 and tot.get("hours") == 42.48 and tot.get("duration") == "42h 29m",
			"S8 Total: 2549 phút = 42,48 giờ (hợp khoảng, không cộng trùng ca chồng, không cộng ca đang mở)",
			str({k: tot.get(k) for k in ("minutes", "hours", "duration")}))
		ok(flt(summary_of(res, "Total Hours")) == 42.48, "S8 ô tóm tắt Total Hours = Total", str(summary_of(res, "Total Hours")))
		ok(str(summary_of(res, "Open Shifts") or "").startswith("1 /"), "S8 ô tóm tắt Open Shifts = 1 ca", str(summary_of(res, "Open Shifts")))
		ok("Long 1" in (tot.get("check") or "") and "Zero 1" in tot.get("check") and "Open 1" in tot.get("check")
			and "Overlap 2" in tot.get("check"), "S8 Total: Check tổng hợp Open / Long / Zero / Overlap", str(tot.get("check")))
		res = run(sysmgr, {**HF, "group_by": "Cashier"})
		g = {r["group"]: r for r in res.get("result") or [] if isinstance(r, dict) and not r.get("is_total_row")}
		gt_ = (total_of(res) or [{}])[0]
		ok(g.get(c1, {}).get("minutes") == 1049 and g.get(c1, {}).get("hours") == 17.48 and g.get(c2, {}).get("minutes") == 1500
			and g.get(c2, {}).get("hours") == 25.0 and gt_.get("minutes") == 2549
			and sum(x["minutes"] for x in g.values()) == gt_.get("minutes"),
			"S8 Group By Cashier: tổng giờ từng thu ngân (c1 17,48 = hợp khoảng; c2 25,00) + Total = tổng các nhóm",
			str({u: (x.get("minutes"), x.get("hours")) for u, x in g.items()}) + f" / Total {gt_.get('minutes')}")
		ok(g.get(c1, {}).get("cashier_name", "").startswith("ZZTEST hrs1"), "S8 Group By Cashier: có tên đầy đủ của thu ngân",
			str(g.get(c1, {}).get("cashier_name")))
		for gb in ("Day", "POS Profile", "Branch"):
			res = run(sysmgr, {**HF, "group_by": gb})
			gt_ = (total_of(res) or [{}])[0]
			ok(gt_.get("minutes") == 2549, f"S8 Group By {gb}: Total giờ = 2549 phút", str(gt_.get("minutes")))
		# cột / ô Cashier không còn Link User (Manager chỉ có Select trên User)
		for gb in ("Shift", "Cashier"):
			cols = run(mgr["A"], {**HF, "group_by": gb}).get("columns") or []
			bad = [c.get("fieldname") for c in cols if isinstance(c, dict) and c.get("fieldtype") == "Link" and c.get("options") == "User"]
			ok(not bad, f"S8 Manager A Group By {gb}: không cột nào Link User", str(bad))
		opts_a = as_user(mgr["A"], lambda: cashier_options())
		opts_b = as_user(mgr["B"], lambda: cashier_options())
		opts_s = as_user(sysmgr, lambda: cashier_options())
		va = {o["value"] for o in opts_a}
		ok({c1, c2} <= va and cashier_b not in va and all(o["label"].endswith(f"({o['value']})") for o in opts_a),
			"S8 cashier_options Manager A: có thu ngân A, không có thu ngân B, nhãn 'Tên (email)'", str(sorted(va)))
		ok(c1 not in {o["value"] for o in opts_b} and cashier_b in {o["value"] for o in opts_b},
			"S8 cashier_options Manager B: không có thu ngân A")
		ok({c1, cashier_b} <= {o["value"] for o in opts_s}, "S8 cashier_options System Manager: có thu ngân A và B")
		ok(not as_user(mgr["A"], lambda: cashier_options(branch=B["branch"])), "S8 cashier_options Manager A lọc Branch B -> rỗng")
		res = run(mgr["A"], {**HF, "cashier": c1})
		ok({r["opening"] for r in rows_of(res)} == {h1, h2, h5}, "S8 Manager A lọc Cashier = thu ngân A (không lỗi quyền): đúng 3 ca",
			str(sorted(r["opening"] for r in rows_of(res))))
		res = run(mgr["A"], {**HF, "cashier": cashier_b})
		ok(not rows_of(res), "S8 Manager A lọc Cashier = thu ngân B -> 0 ca (không lộ)")
		ok(not as_user(mgr["A"], lambda: bool(frappe.has_permission("User", "read", doc=c1))),
			"S8 Manager A vẫn không Read được bản ghi User (/app/user/<email> bị chặn)")
	except Exception:
		ok(False, "Lỗi ngoài dự kiến")
		traceback.print_exc()
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for dt, n in raw_rows:  # ca thô S8 (đã rollback; xóa phòng khi có commit ngầm)
			try:
				frappe.db.delete(dt, {"name": n})
				frappe.db.commit()
			except Exception:  # noqa: BLE001
				frappe.db.rollback()
		for e in users_made:
			frappe.clear_cache(user=e)
		# ERPNext chặn hủy phiếu đóng ca khi POS Profile còn ca "Open" (pos_closing_entry.check_pce_is_cancellable) -> ca đang mở của
		# QUÁN THỬ (A2, B1) đánh dấu Closed trước (dữ liệu thử, zz_test_shop xóa ngay sau). Trước 2026-12-05 thiếu bước này nên mỗi lần
		# chạy sót phiếu đóng ca + hóa đơn của quán thử.
		for s in shops:
			try:
				for op in frappe.get_all("POS Opening Entry", filters={"pos_profile": s["pos_profile"], "docstatus": 1, "status": "Open"},
						pluck="name"):
					frappe.db.set_value("POS Opening Entry", op, "status", "Closed", update_modified=False)
				frappe.db.commit()
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa đánh dấu được ca thử {s['tag']}: {str(ex)[:120]}")
		# đóng ca: hủy phiếu (ERPNext bỏ gộp: hủy Merge Log + Sales Invoice), xóa Merge Log, Sales Invoice + sổ, phiếu đóng ca
		for ce_name in closings:
			try:
				logs = frappe.get_all("POS Invoice Merge Log", filters={"pos_closing_entry": ce_name},
					fields=["name", "consolidated_invoice", "consolidated_credit_note"])

				def _drop(ce_name=ce_name, logs=logs):
					c = frappe.get_doc("POS Closing Entry", ce_name)
					if c.docstatus == 1:
						c.flags.ignore_permissions = True
						c.cancel()
					for lg in logs:
						for si in (lg.consolidated_invoice, lg.consolidated_credit_note):
							if si and frappe.db.exists("Sales Invoice", si):
								if frappe.db.get_value("Sales Invoice", si, "docstatus") == 1:
									frappe.get_doc("Sales Invoice", si).cancel()
								for ledger in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry"):
									frappe.db.delete(ledger, {"voucher_type": "Sales Invoice", "voucher_no": si})
						if frappe.db.exists("POS Invoice Merge Log", lg.name):
							if frappe.db.get_value("POS Invoice Merge Log", lg.name, "docstatus") == 1:
								frappe.get_doc("POS Invoice Merge Log", lg.name).cancel()
							frappe.delete_doc("POS Invoice Merge Log", lg.name, force=1, ignore_permissions=True)
						for si in (lg.consolidated_invoice, lg.consolidated_credit_note):
							if si and frappe.db.exists("Sales Invoice", si):
								frappe.delete_doc("Sales Invoice", si, force=1, ignore_permissions=True)
					frappe.delete_doc("POS Closing Entry", ce_name, force=1, ignore_permissions=True)

				retry(_drop)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa dọn được phiếu đóng ca {ce_name} (dọn tay: hủy + xóa Merge Log / Sales Invoice): {str(ex)[:160]}")
		for s in shops:
			try:
				zz_test_shop("drop", s["tag"])
			except Exception as ex:  # noqa: BLE001
				print(f"WARN dọn quán thử {s['tag']}: {str(ex)[:120]}")
		for e in [x for x in users_made if frappe.db.exists("User", x)]:
			try:
				for up in frappe.get_all("User Permission", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "User Permission", up, force=1, ignore_permissions=True)
				for c in frappe.get_all("Contact", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "Contact", c, force=1, ignore_permissions=True)
				retry(frappe.delete_doc, "User", e, force=1, ignore_permissions=True)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa xóa được user {e}: {str(ex)[:100]}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
