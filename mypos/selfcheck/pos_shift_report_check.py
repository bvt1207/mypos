def check_pos_shift_report():
	"""POS Shift Report (mypos 0.4.0, docs/rules/reports.md §5). Tự dựng dữ liệu 2 chi nhánh thử, dọn trong finally.

	    bench --site <site> execute mypos.selfcheck.pos_shift_report_check.check_pos_shift_report

	Dữ liệu: quán thử A, B (test_shop, không mở ca sẵn).
	  A1 = ca ĐÃ ĐÓNG của Administrator: mở hôm qua 07:00, 3 hóa đơn tiền mặt (posting hôm qua 08:15 / 12:30 / 19:45), đóng ca thật bằng
	       POS Closing Entry (ERPNext gộp thành Sales Invoice).
	  A2 = ca ĐANG MỞ của Administrator: 1 hóa đơn tiền mặt, 1 hóa đơn chuyển khoản (mode Bank của quán), 1 đơn nháp bị hủy.
	  B  = ca ĐANG MỞ của thu ngân tạm: 2 hóa đơn tiền mặt.
	  User tạm: Manager A, Manager B (POS MANAGER + User Permission Branch + POS Profile như seed), System Manager, thu ngân B, Kitchen.
	S1 System Manager lọc Branch A: đúng 2 ca; A1 đóng (có Closing, End khác "Open"), 3 hóa đơn, tổng / Cash đúng, Bank 0;
	   A2 mở ("Open"), 2 hóa đơn, 1 hủy, Cash = Bank = 1 hóa đơn; trung bình = tổng / số hóa đơn.
	S2 lọc Shift Status Closed / Open, POS Profile, Cashier; Branch B: 1 ca, 2 hóa đơn.
	S3 biểu đồ theo giờ (posting_time) khớp giờ các hóa đơn của A; report_summary có giờ cao điểm.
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
	results, users_made, shops, closings = [], [], [], []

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
		return [r for r in res.get("result") or [] if isinstance(r, dict) and r.get("opening")]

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
		ok(r2.get("invoices") == 2 and r2.get("cancelled") == 1 and round(flt(r2.get("cash"))) == round(gt([a2_cash]))
			and round(flt(r2.get("bank"))) == round(gt([a2_bank])) and round(flt(r2.get("total"))) == round(gt([a2_cash, a2_bank])),
			"S1 A2: 2 hóa đơn, 1 hủy, Cash = hóa đơn tiền mặt, Bank / QR = hóa đơn chuyển khoản",
			f"{r2.get('invoices')} / {r2.get('cancelled')} / {r2.get('cash')} / {r2.get('bank')} / {r2.get('total')}")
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
		for n in a1_inv + [a2_cash, a2_bank]:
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
	except Exception:
		ok(False, "Lỗi ngoài dự kiến")
		traceback.print_exc()
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for e in users_made:
			frappe.clear_cache(user=e)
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
