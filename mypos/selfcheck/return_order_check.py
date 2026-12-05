def check_return_order():
	"""Luồng trả đơn (mypos 0.5.0, docs/rules/returns.md). Quán thử A + B (test_shop) + tồn tạm (stock_fixture), dọn trong finally.

	    bench --site <site> execute mypos.selfcheck.return_order_check.check_return_order

	Món: CF 30.000 (không pha chế), TS 35.000 (pha chế), STK 10.000 (tồn kho, không pha chế), DRK 10.000 (Product Bundle ING x2 + ICE x1,
	pha chế), FREE 20.000 (luật tạm mua 2 tặng 1). User tạm: quản lý A / B (POS MANAGER, thuộc profile A / B), thu ngân A / B, pha chế,
	System Manager (thuộc profile A).
	R1 đơn chỉ món không pha chế -> trả toàn bộ: chứng từ trả âm, Cash, owner = thu ngân của ca, người trả ghi riêng; đơn gốc "Đã trả toàn bộ".
	R2 đơn có món pha chế "Chưa làm": trả một phần -> Pha chế / TV chỉ còn món chưa trả; trả nốt -> "Đã trả hàng", rời màn Pha chế.
	R3 "Đã làm": dòng pha chế khóa, server từ chối.
	R4 đơn hỗn hợp đã pha chế: chỉ trả được dòng không pha chế.
	R5 "Không thực hiện được" trả được; "Khách không nhận" bị chặn.
	R6 90.000 -> trả 30.000 rồi 60.000; lần ba bị chặn; tổng hoàn = 90.000.
	R7 đơn gốc chuyển khoản -> hoàn tiền mặt (Mode of Payment Cash của profile).
	R8 tồn khả dụng tăng lại ngay (món tồn kho + nguyên liệu Product Bundle).
	R9 chặn đường vòng: make_sales_return + insert, frappe.client.insert (REST), ngữ cảnh của đơn khác.
	R10 quyền: thu ngân trả được đơn trong ca của mình (lý do bắt buộc, người trả ghi lại), System Manager trả được, pha chế bị từ chối.
	R11 không có ca mở / đơn không thuộc ca đang mở -> chặn (quản lý + thu ngân).
	R12 tranh chấp (tuần tự): pha chế bấm trước -> trả bị từ chối; trả hết món pha chế trước -> pha chế bị từ chối.
	R13 gửi lặp cùng request_id -> một chứng từ.
	R14 hàng tặng: trả một phần bị chặn, trả toàn bộ = đúng số đã thu.
	R15 giảm hóa đơn 3,33%: trả một phần nhiều lần, tổng hoàn = đã thu (không lệch 1 đồng).
	R16 đổi điểm: trả một phần bị chặn; trả toàn bộ hoàn đủ điểm đã đổi, điểm tích còn 0.
	R17 quản lý / thu ngân chi nhánh A không trả / xem được đơn chi nhánh B; thu ngân B trả được.
	R19 tab "Đã trả": return_order trả mã chứng từ; danh sách chỉ chứng từ trả (không đơn gốc), thẻ (đơn gốc, tiền âm, người, giờ, Chưa in),
	    số đếm (summary + get_orders_shift), chi tiết chứng từ, ghi "Đã in" (quyền + chi nhánh + chỉ chứng từ trả), Lịch sử, chi nhánh khác không thấy.
	R18 đóng ca thật (ERPNext commit khi gộp; dọn phiếu đóng ca / Merge Log / Sales Invoice + khôi phục Allow Negative Stock): tiền mặt kỳ vọng = bán - hoàn; gộp OK, credit note trỏ hóa đơn hợp nhất; sổ kho ròng đúng.
	"""
	import time
	import traceback
	from collections import defaultdict

	import frappe
	from frappe.utils import add_days, cint, flt, nowdate

	from mypos.mypos.api import order_status_api as OS
	from mypos.mypos.api import pos_api as P
	from mypos.mypos.api import return_api as RA
	from mypos.mypos.doctype.pos_invoice_hooks import order_return as R
	from mypos.mypos.doctype.pos_invoice_hooks import stock_availability as SA
	from mypos.selfcheck.stock_fixture import zz_stock_fixture
	from mypos.selfcheck.test_shop import zz_test_shop

	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	PREFIX = "zz.test.ret"
	results, users_made, shops, extra, closings = [], [], [], {"lp": None}, []

	def drop_closing(ce_name):
		"""Hủy + xóa phiếu đóng ca thử: Merge Log, Sales Invoice gộp / trả (+ sổ), phiếu đóng ca (như pos_shift_report_check)."""
		logs = frappe.get_all("POS Invoice Merge Log", filters={"pos_closing_entry": ce_name},
			fields=["name", "consolidated_invoice", "consolidated_credit_note"])

		def _drop():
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
				for si in (lg.consolidated_credit_note, lg.consolidated_invoice):
					if si and frappe.db.exists("Sales Invoice", si):
						frappe.delete_doc("Sales Invoice", si, force=1, ignore_permissions=True)
			frappe.delete_doc("POS Closing Entry", ce_name, force=1, ignore_permissions=True)

		retry(_drop)

	def ok(case, cond, detail=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {case}" + (f" — {detail}" if detail and not cond else ""))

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

	def as_user(user, fn, *args, **kwargs):
		frappe.set_user(user)
		crc()
		try:
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")
			crc()

	def fails(user, fn, *args, exc=frappe.ValidationError, **kwargs):
		"""True nếu fn ném `exc` (rollback phần dở). Trả (True/False, thông báo)."""
		try:
			as_user(user, fn, *args, **kwargs)
			frappe.db.commit()
			return False, "không lỗi"
		except exc as e:
			frappe.db.rollback()
			frappe.clear_messages()
			return True, str(e)[:160]

	def mkuser(label, roles, profile=None):
		email = f"{PREFIX}.{label}.{frappe.generate_hash(length=5).lower()}@example.com"
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
			"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles]})
		u.flags.no_welcome_mail = True
		u.insert(ignore_permissions=True)
		users_made.append(email)
		if profile:
			prof = frappe.get_doc("POS Profile", profile)
			prof.append("applicable_for_users", {"user": email, "default": 1})
			prof.save(ignore_permissions=True)
		return email

	def L(code, qty=1):
		return {"item_code": code, "qty": qty, "options": []}

	def paid(shop, lines, bank=False, customer=None, redeem_points=0):
		kw = {"customer_name": customer} if customer else {}
		r = P.create_draft_order(lines, "Take Away", mode_of_payment=shop["mop_cash"], branch_name=shop["branch"],
			price_list=shop["price_list"], redeem_points=redeem_points, **kw)
		if bank:
			inv = frappe.get_doc("POS Invoice", r["invoice_name"])
			inv.set("payments", [{"mode_of_payment": shop["mop_bank"], "amount": inv.rounded_total or inv.grand_total}])
			inv.save(ignore_permissions=True)
			inv.submit()
		else:
			P.pay_cash(r["invoice_name"])
		frappe.db.commit()
		return r["invoice_name"]

	def rows_of(name):
		return {r.item_code: r.name for r in frappe.get_doc("POS Invoice", name).items}

	def ret(user, name, sel, rid=None, reason="ZZTEST khách đổi ý"):
		"""sel = {item_code: qty} -> return_order dưới `user`. Commit."""
		rows = rows_of(name)
		items = [{"row": rows[c], "qty": q} for c, q in sel.items()]
		res = as_user(user, RA.return_order, name, items, reason, rid or frappe.generate_hash(length=24))
		frappe.db.commit()
		return res

	def doc(name):
		return frappe.get_doc("POS Invoice", name)

	frappe.set_user("Administrator")
	# Một thu ngân chỉ giữ MỘT ca mở (ERPNext): quán A mở ca cho Administrator, quán B mở ca cho thu ngân tạm của B (bên dưới).
	for _k in ("A", "B"):
		s = zz_test_shop("create", open_shift=(_k == "A"))
		if not s.get("ok"):
			for done in shops:
				zz_test_shop("drop", done["tag"])
			print(f"SKIP: {s.get('reason')}")
			print("KẾT QUẢ: SKIP")
			return None
		shops.append(s)
	A, B = shops
	t = A["tag"]
	try:
		fx = zz_stock_fixture(A, stock={"STK": {"qty": 50, "menu": 1, "kitchen": 0}, "ING": {"qty": 100}, "ICE": {"qty": 100}},
			bundles={"DRK": {"items": {"ING": 2, "ICE": 1}, "kitchen": 1}}, flags={"CF": 0, "TS": 1, "FREE": 1})
		fxb = zz_stock_fixture(B, stock={"STK": {"qty": 50, "menu": 1, "kitchen": 0}})
		c, wh = fx["codes"], fx["warehouse"]
		CF, TS, FREE = A["item"], A["item_options"], A["item_free"]
		mgr_a = mkuser("mgra", ["POS MANAGER"], A["pos_profile"])
		mgr_b = mkuser("mgrb", ["POS MANAGER"], B["pos_profile"])
		cashier = mkuser("cashier", ["POS CASHIER"], A["pos_profile"])
		kitchen = mkuser("kitchen", ["POS KITCHEN"], A["pos_profile"])
		cashier_b = mkuser("cashierb", ["POS CASHIER"], B["pos_profile"])
		sysmgr = mkuser("sysmgr", ["System Manager"], A["pos_profile"])
		company = A["company"]
		ob = frappe.get_doc({"doctype": "POS Opening Entry", "period_start_date": frappe.utils.now_datetime(), "posting_date": nowdate(),
			"company": company, "pos_profile": B["pos_profile"], "user": cashier_b,
			"balance_details": [{"mode_of_payment": B["mop_cash"], "opening_amount": 0}]})
		ob.insert(ignore_permissions=True)
		ob.submit()
		B["opening"] = ob.name
		frappe.db.commit()
		currency = frappe.db.get_value("Price List", A["price_list"], "currency")
		frappe.get_doc({"doctype": "Pricing Rule", "title": f"{t} Mua 2 tang 1", "apply_on": "Item Code", "items": [{"item_code": FREE}],
			"price_or_product_discount": "Product", "selling": 1, "min_qty": 2, "same_item": 1, "free_qty": 1, "company": company,
			"priority": 20}).insert(ignore_permissions=True)
		frappe.db.commit()
		for u in users_made:
			frappe.clear_cache(user=u)

		# R1 đơn chỉ món không pha chế (STK x2, CF x1) -> trả toàn bộ
		n1 = paid(A, [L(c["STK"], 2), L(CF)])
		opt = as_user(mgr_a, RA.get_return_options, n1)
		ok("R1 đơn không pha chế: trả một phần được, mọi dòng mở", opt["mode"] == "partial" and not any(x["locked"] for x in opt["lines"]),
			str(opt["mode"]))
		res = ret(mgr_a, n1, {c["STK"]: 2, CF: 1})
		rd, od = doc(res["return_name"]), doc(n1)
		ok("R1 chứng từ trả: is_return, -50.000, 1 dòng Cash âm, owner = thu ngân của ca, người trả = quản lý",
			rd.is_return and rd.return_against == n1 and round(rd.grand_total) == -50000 and len(rd.payments) == 1
			and rd.payments[0].mode_of_payment == A["mop_cash"] and round(rd.payments[0].amount) == -50000
			and rd.owner == "Administrator" and rd.custom_return_by == mgr_a and rd.custom_return_reason,
			f"{rd.grand_total} / {[(p.mode_of_payment, p.amount) for p in rd.payments]} / {rd.owner} / {rd.custom_return_by}")
		ok("R1 đơn gốc: Credit Note Issued, Đã trả toàn bộ, hoàn 50.000, pha chế 'Đã trả hàng'",
			od.status == "Credit Note Issued" and od.custom_return_state == R.RETURN_STATE_FULL and round(od.custom_returned_amount) == 50000
			and od.custom_kitchen_status == R.KS_RETURNED, f"{od.status} / {od.custom_return_state} / {od.custom_returned_amount} / {od.custom_kitchen_status}")
		# custom_kitchen_status là Select không có lựa chọn trống -> Frappe có thể tự gán lựa chọn đầu; chứng từ trả (status "Return") không bao giờ
		# vào màn Pha chế / TV / hàng chờ vì các màn lọc status Paid / Credit Note Issued.
		ok("R1 chứng từ trả không mang mã thanh toán / thẻ / điểm của đơn gốc, không vào màn Pha chế",
			not rd.get("payment_code") and not rd.get("buzzer") and not flt(rd.get("redeemed_points"))
			and rd.name not in {o["name"] for o in as_user(mgr_a, P.get_kitchen_orders)},
			f"{rd.get('payment_code')} / {rd.get('buzzer')} / {rd.get('redeemed_points')}")
		det = as_user(mgr_a, P.get_order_detail, n1)
		ok("R1 chi tiết đơn: returns + return_state, không còn trả được", det["return_state"] == R.RETURN_STATE_FULL
			and len(det["returns"]) == 1 and det["returns"][0]["by"] == mgr_a and not det["can_return"], str(det.get("return_block_reason")))

		# R2 đơn pha chế Chưa làm: TS x1 + DRK x1 -> trả DRK, rồi trả TS
		n2 = paid(A, [L(TS), L(c["DRK"])])
		ok("R2 đơn pha chế -> Chưa làm", doc(n2).custom_kitchen_status == "Chưa làm")
		ret(mgr_a, n2, {c["DRK"]: 1})
		ko = {o["name"]: o for o in as_user(mgr_a, P.get_kitchen_orders, status="Chưa làm")}.get(n2)
		ok("R2 trả một phần: màn Pha chế chỉ còn TS", ko and [i["item_code"] for i in ko["items"]] == [TS], str(ko and ko["items"]))
		board = as_user(mgr_a, OS.get_order_status_board, A["pos_profile"])
		entry = next((x for x in board["preparing"] if x["code"] == OS.short_order_code(n2)), None)
		ok("R2 màn TV: chỉ còn 1 món", entry and len(entry["items"]) == 1, str(entry))
		ok("R2 đơn gốc: Đã trả một phần, vẫn Chưa làm", doc(n2).custom_return_state == R.RETURN_STATE_PARTIAL
			and doc(n2).custom_kitchen_status == "Chưa làm")
		ret(mgr_a, n2, {TS: 1})
		ko = {o["name"] for o in as_user(mgr_a, P.get_kitchen_orders)}
		ok("R2 trả nốt: 'Đã trả hàng', không còn ở màn Pha chế", doc(n2).custom_kitchen_status == R.KS_RETURNED and n2 not in ko)

		# R3 Đã làm -> dòng pha chế khóa
		n3 = paid(A, [L(TS)])
		as_user(mgr_a, P.set_kitchen_status, n3, "Đã làm")
		frappe.db.commit()
		opt = as_user(mgr_a, RA.get_return_options, n3)
		ok("R3 'Đã làm': mode blocked, dòng TS khóa 'Đã pha chế, không thể trả'", opt["mode"] == "blocked"
			and opt["lines"][0]["locked"] and opt["lines"][0]["lock_reason"] == R.LOCKED_KITCHEN_MSG, str(opt["mode"]))
		bad, msg = fails(mgr_a, RA.return_order, n3, [{"row": rows_of(n3)[TS], "qty": 1}], "x", frappe.generate_hash(length=24))
		ok("R3 server từ chối trả món đã pha chế", bad, msg)
		det = as_user(mgr_a, P.get_order_detail, n3)
		ok("R3 chi tiết đơn: can_return = false + lý do", not det["can_return"] and det["return_block_reason"], str(det["return_block_reason"]))

		# R4 đơn hỗn hợp đã pha chế: TS + STK
		n4 = paid(A, [L(TS), L(c["STK"])])
		as_user(mgr_a, P.set_kitchen_status, n4, "Đã làm")
		frappe.db.commit()
		opt = as_user(mgr_a, RA.get_return_options, n4)
		lk = {x["item_code"]: x["locked"] for x in opt["lines"]}
		ok("R4 hỗn hợp: TS khóa, STK mở", opt["mode"] == "partial" and lk == {TS: True, c["STK"]: False}, str(lk))
		bad, msg = fails(mgr_a, RA.return_order, n4, [{"row": rows_of(n4)[TS], "qty": 1}], "x", frappe.generate_hash(length=24))
		ok("R4 trả TS (đã pha chế) bị từ chối", bad, msg)
		res = ret(mgr_a, n4, {c["STK"]: 1})
		ok("R4 trả STK được: -10.000", round(res["refund"]) == 10000 and doc(n4).custom_kitchen_status == "Đã làm", str(res))

		# R5 Không thực hiện được / Khách không nhận
		n5 = paid(A, [L(TS)])
		as_user(mgr_a, P.resolve_open_order, n5, "Không thực hiện được", "ZZTEST hết nguyên liệu")
		frappe.db.commit()
		res = ret(mgr_a, n5, {TS: 1})
		ok("R5 'Không thực hiện được' trả được, giữ trạng thái kết thúc", round(res["refund"]) == 35000
			and doc(n5).custom_kitchen_status == "Không thực hiện được" and doc(n5).custom_return_state == R.RETURN_STATE_FULL)
		n5b = paid(A, [L(TS)])
		as_user(mgr_a, P.resolve_open_order, n5b, "Khách không nhận", "ZZTEST")
		frappe.db.commit()
		ok("R5 'Khách không nhận' bị chặn", as_user(mgr_a, RA.get_return_options, n5b)["mode"] == "blocked")

		# R6 90.000 -> 30.000 + 60.000
		n6 = paid(A, [L(CF, 3)])
		r6a = ret(mgr_a, n6, {CF: 1})
		r6b = ret(mgr_a, n6, {CF: 2})
		opt = as_user(mgr_a, RA.get_return_options, n6)
		ok("R6 90.000: trả 30.000 rồi 60.000, tổng hoàn 90.000, hết món trả", round(r6a["refund"]) == 30000 and round(r6b["refund"]) == 60000
			and round(doc(n6).custom_returned_amount) == 90000 and opt["mode"] == "blocked", f"{r6a['refund']} / {r6b['refund']} / {opt['mode']}")
		bad, msg = fails(mgr_a, RA.return_order, n6, [{"row": rows_of(n6)[CF], "qty": 1}], "x", frappe.generate_hash(length=24))
		ok("R6 lần trả thứ ba bị chặn", bad, msg)
		# Không có tab / bộ lọc riêng cho đơn đã trả: đơn vẫn nằm trong "Đã thanh toán" của ca, mang trạng thái trả (huy hiệu).
		paid_rows = {o["name"]: o for o in as_user(cashier, P.get_orders, status="paid", limit=200)}
		ok("R6 đơn đã trả vẫn ở danh sách 'Đã thanh toán' với huy hiệu 'Đã trả toàn bộ' + số đã hoàn",
			n6 in paid_rows and paid_rows[n6].get("custom_return_state") == R.RETURN_STATE_FULL
			and round(flt(paid_rows[n6].get("custom_returned_amount"))) == 90000, str(paid_rows.get(n6)))

		# R7 gốc chuyển khoản -> hoàn tiền mặt
		n7 = paid(A, [L(CF)], bank=True)
		res = ret(mgr_a, n7, {CF: 1})
		rd = doc(res["return_name"])
		mtype = frappe.db.get_value("Mode of Payment", rd.payments[0].mode_of_payment, "type")
		ok("R7 đơn gốc QR/Bank -> chứng từ trả chỉ một dòng Cash", len(rd.payments) == 1 and mtype == "Cash", str(rd.payments[0].mode_of_payment))

		# R8 tồn khả dụng
		before = SA.available_map([c["STK"], c["ING"], c["ICE"]], wh)
		n8 = paid(A, [L(c["STK"], 3), L(c["DRK"], 2)])
		mid = SA.available_map([c["STK"], c["ING"], c["ICE"]], wh)
		ret(mgr_a, n8, {c["STK"]: 1, c["DRK"]: 1})
		after = SA.available_map([c["STK"], c["ING"], c["ICE"]], wh)
		q = lambda m, k: flt(m[c[k]][0])  # noqa: E731
		ok("R8 tồn khả dụng tăng lại ngay: STK +1, ING +2, ICE +1",
			q(mid, "STK") == q(before, "STK") - 3 and q(after, "STK") == q(mid, "STK") + 1 and q(after, "ING") == q(mid, "ING") + 2
			and q(after, "ICE") == q(mid, "ICE") + 1, f"{before} -> {mid} -> {after}")

		# R9 chặn đường vòng
		from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return

		n9 = paid(A, [L(CF)])

		def desk_return():
			d = make_sales_return(n9)
			d.flags.ignore_permissions = True
			d.insert()

		bad, msg = fails("Administrator", desk_return, exc=frappe.PermissionError)
		ok("R9 Desk Create > Return (make_sales_return + insert) bị chặn, kể cả Administrator", bad, msg)

		def rest_insert():
			from frappe.client import insert

			d = make_sales_return(n9).as_dict()
			d["flags"] = {"mypos_return": 1}  # flags từ JSON bị Frappe bỏ qua
			insert(frappe.as_json(d))

		bad, msg = fails("Administrator", rest_insert, exc=frappe.PermissionError)
		ok("R9 REST frappe.client.insert chứng từ trả bị chặn", bad, msg)

		def other_ctx():
			d = make_sales_return(n9)
			d.flags.ignore_permissions = True
			with R.return_context(n1):  # ngữ cảnh của đơn khác
				d.insert()

		bad, msg = fails("Administrator", other_ctx, exc=frappe.PermissionError)
		ok("R9 ngữ cảnh trả của đơn khác không dùng được", bad, msg)
		ok("R9 không có chứng từ trả nào của n9", not frappe.db.exists("POS Invoice", {"is_return": 1, "return_against": n9}))

		# R10 quyền (2026-12-05): thu ngân + quản lý + System Manager trả được; pha chế bị từ chối
		b1, _m = fails(kitchen, RA.get_return_options, n9, exc=frappe.PermissionError)
		b2, _m2 = fails(kitchen, RA.return_order, n9, [{"row": rows_of(n9)[CF], "qty": 1}], "x", frappe.generate_hash(length=24),
			exc=frappe.PermissionError)
		ok("R10 pha chế (POS KITCHEN) không xem / không trả được", b1 and b2)
		det = as_user(cashier, P.get_order_detail, n9)
		ok("R10 chi tiết đơn của thu ngân: can_return = true", det["can_return"], str(det.get("return_block_reason")))
		n10 = paid(A, [L(CF, 2)])
		bad, msg = fails(cashier, RA.return_order, n10, [{"row": rows_of(n10)[CF], "qty": 1}], "   ", frappe.generate_hash(length=24))
		ok("R10 thu ngân: thiếu lý do -> bị từ chối", bad, msg)
		res = ret(cashier, n10, {CF: 1})
		rd = doc(res["return_name"])
		ok("R10 thu ngân trả được đơn trong ca của mình: Cash âm, người trả = thu ngân, owner = thu ngân của ca",
			round(res["refund"]) == 30000 and rd.custom_return_by == cashier and rd.owner == "Administrator"
			and frappe.db.get_value("Mode of Payment", rd.payments[0].mode_of_payment, "type") == "Cash" and rd.custom_return_at,
			f"{res} / {rd.custom_return_by} / {rd.owner}")
		res = ret(sysmgr, n10, {CF: 1})
		ok("R10 System Manager trả được (phần còn lại)", round(res["refund"]) == 30000 and doc(n10).custom_return_state == R.RETURN_STATE_FULL)

		# R11 ca (quản lý và thu ngân)
		frappe.db.set_value("POS Opening Entry", A["opening"], "status", "Closed", update_modified=False)
		blocked_no_shift = all(as_user(u, RA.get_return_options, n9)["mode"] == "blocked" for u in (mgr_a, cashier))
		bad_ns, _m = fails(cashier, RA.return_order, n9, [{"row": rows_of(n9)[CF], "qty": 1}], "x", frappe.generate_hash(length=24))
		frappe.db.set_value("POS Opening Entry", A["opening"], "status", "Open", update_modified=False)
		frappe.db.set_value("POS Invoice", n9, "owner", cashier, update_modified=False)
		blocked_other = all(as_user(u, RA.get_return_options, n9)["mode"] == "blocked" for u in (mgr_a, cashier))
		frappe.db.set_value("POS Invoice", n9, "owner", "Administrator", update_modified=False)
		frappe.db.commit()
		ok("R11 không có ca mở -> chặn (quản lý + thu ngân, server từ chối); đơn không thuộc ca đang mở -> chặn",
			blocked_no_shift and bad_ns and blocked_other)

		# R12 tranh chấp (tuần tự)
		n12 = paid(A, [L(TS), L(CF)])
		ret(mgr_a, n12, {TS: 1})
		ok("R12 trả hết món pha chế (còn món quầy) -> đơn chuyển 'Đã làm'", doc(n12).custom_kitchen_status == "Đã làm")
		n12b = paid(A, [L(TS)])
		ret(mgr_a, n12b, {TS: 1})
		bad, msg = fails(mgr_a, P.set_kitchen_status, n12b, "Đã làm")
		ok("R12 trả trước -> pha chế bấm 'Đã làm' bị từ chối", bad, msg)

		# R13 gửi lặp
		n13 = paid(A, [L(CF, 2)])
		rid = frappe.generate_hash(length=24)
		a1 = ret(mgr_a, n13, {CF: 1}, rid=rid)
		a2 = ret(mgr_a, n13, {CF: 1}, rid=rid)
		cnt = frappe.db.count("POS Invoice", {"is_return": 1, "return_against": n13, "docstatus": 1})
		ok("R13 cùng request_id -> một chứng từ, lần 2 idempotent", a1["return_name"] == a2["return_name"] and a2["idempotent"] and cnt == 1,
			f"{a1['return_name']} / {a2['return_name']} / {cnt}")

		# R14 hàng tặng
		n14 = paid(A, [L(FREE, 2)])
		d14 = doc(n14)
		has_gift = any(r.is_free_item for r in d14.items)
		opt = as_user(mgr_a, RA.get_return_options, n14)
		ok("R14 đơn có hàng tặng -> chỉ trả toàn bộ", has_gift and opt["mode"] == "full_only", f"{has_gift} / {opt['mode']}")
		paid_row = next(r.name for r in d14.items if not r.is_free_item)
		bad, msg = fails(mgr_a, RA.return_order, n14, [{"row": paid_row, "qty": 1}], "x", frappe.generate_hash(length=24))
		ok("R14 trả một phần bị chặn", bad, msg)
		items = [{"row": r.name, "qty": int(r.qty)} for r in d14.items]
		res = as_user(mgr_a, RA.return_order, n14, items, "ZZTEST", frappe.generate_hash(length=24))
		frappe.db.commit()
		ok("R14 trả toàn bộ = đúng số đã thu", round(res["refund"]) == round(R.invoice_amount(d14)), f"{res['refund']} / {R.invoice_amount(d14)}")

		# R15 giảm hóa đơn 3,33% (ngưỡng 100.000), trả một phần nhiều lần
		frappe.get_doc({"doctype": "Pricing Rule", "title": f"{t} HD giam 3.33", "apply_on": "Transaction",
			"price_or_product_discount": "Price", "rate_or_discount": "Discount Percentage", "discount_percentage": 3.33,
			"min_amt": 100000, "apply_discount_on": "Grand Total", "for_price_list": A["price_list"], "selling": 1, "company": company,
			"currency": currency, "valid_from": nowdate()}).insert(ignore_permissions=True)
		frappe.db.commit()
		for combo in ([{CF: 1}, {TS: 1}, {CF: 2, TS: 1}], [{TS: 2}, {CF: 3}], [{CF: 1}, {CF: 2, TS: 2}]):
			n15 = paid(A, [L(CF, 3), L(TS, 2)])
			d15 = doc(n15)
			paid_amt = R.invoice_amount(d15)
			refunds = [ret(mgr_a, n15, sel)["refund"] for sel in combo]
			ok(f"R15 giảm hóa đơn {d15.discount_amount:,.0f}: {len(combo)} lần trả, tổng hoàn = đã thu {paid_amt:,.0f}",
				flt(d15.discount_amount) > 0 and round(sum(refunds), 2) == round(paid_amt, 2) and all(x > 0 for x in refunds),
				f"{refunds} / {paid_amt}")
		frappe.db.set_value("Pricing Rule", {"title": f"{t} HD giam 3.33"}, "disable", 1)
		frappe.db.commit()

		# R16 đổi điểm
		expense = frappe.get_cached_value("Company", company, "default_expense_account") or frappe.db.get_value(
			"Account", {"company": company, "root_type": "Expense", "is_group": 0}, "name")
		cc = frappe.get_cached_value("Company", company, "cost_center")
		lp = frappe.get_doc({"doctype": "Loyalty Program", "loyalty_program_name": f"{t} LP", "loyalty_program_type": "Single Tier Program",
			"from_date": add_days(nowdate(), -1), "conversion_factor": 100, "company": company, "expense_account": expense,
			"cost_center": cc, "collection_rules": [{"tier_name": "Base", "collection_factor": 1000000, "min_spent": 0}]}).insert(ignore_permissions=True)
		extra["lp"] = lp.name
		member = frappe.get_doc({"doctype": "Customer", "customer_name": f"{t} Thanh vien", "customer_type": "Individual",
			"customer_group": frappe.db.get_value("Customer", A["walk_in"], "customer_group"),
			"territory": frappe.db.get_value("Customer", A["walk_in"], "territory"), "loyalty_program": lp.name}).insert(ignore_permissions=True).name
		frappe.get_doc({"doctype": "Loyalty Point Entry", "loyalty_program": lp.name, "loyalty_program_tier": "Base", "customer": member,
			"loyalty_points": 50, "purchase_amount": 0, "expiry_date": add_days(nowdate(), 365), "posting_date": nowdate(),
			"company": company, "invoice_type": "POS Invoice"}).insert(ignore_permissions=True)
		frappe.db.commit()

		def points():
			return flt(frappe.db.sql("select sum(loyalty_points) from `tabLoyalty Point Entry` where customer=%s", member)[0][0])

		p0 = points()
		n16 = paid(A, [L(CF, 2)], customer=member, redeem_points=10)
		p1 = points()
		opt = as_user(mgr_a, RA.get_return_options, n16)
		ok("R16 đơn đổi 10 điểm -> chỉ trả toàn bộ", p1 == p0 - 10 and opt["mode"] == "full_only", f"{p0} -> {p1} / {opt['mode']}")
		bad, msg = fails(mgr_a, RA.return_order, n16, [{"row": rows_of(n16)[CF], "qty": 1}], "x", frappe.generate_hash(length=24))
		ok("R16 trả một phần bị chặn", bad, msg)
		res = ret(mgr_a, n16, {CF: 2})
		p2 = points()
		ok("R16 trả toàn bộ: hoàn đúng số đã thu, điểm về như trước khi mua (hoàn 10 điểm đổi, điểm tích = 0)",
			round(res["refund"]) == round(R.invoice_amount(doc(n16))) and p2 == p0, f"{res['refund']} / điểm {p0} -> {p1} -> {p2}")

		# R17 chi nhánh
		# Đơn chi nhánh B do thu ngân của ca B bán (owner = thu ngân của ca -> trả được, đóng ca gom được).
		nb = as_user(cashier_b, paid, B, [L(fxb["codes"]["STK"])])
		bad, msg = fails(mgr_a, RA.get_return_options, nb, exc=frappe.DoesNotExistError)
		bad2, _m = fails(mgr_a, RA.return_order, nb, [{"row": rows_of(nb)[fxb["codes"]["STK"]], "qty": 1}], "x",
			frappe.generate_hash(length=24), exc=frappe.DoesNotExistError)
		ok("R17 quản lý A không xem / không trả được đơn chi nhánh B", bad and bad2, msg)
		bad3, _m = fails(cashier, RA.get_return_options, nb, exc=frappe.DoesNotExistError)
		bad4, _m = fails(cashier, RA.return_order, nb, [{"row": rows_of(nb)[fxb["codes"]["STK"]], "qty": 1}], "x",
			frappe.generate_hash(length=24), exc=frappe.DoesNotExistError)
		ok("R17 thu ngân A không xem / không trả được đơn chi nhánh B", bad3 and bad4)
		ok("R17 quản lý B xem được đơn chi nhánh B", as_user(mgr_b, RA.get_return_options, nb)["mode"] == "partial")
		res = ret(cashier_b, nb, {fxb["codes"]["STK"]: 1})
		ok("R17 thu ngân B trả được đơn chi nhánh B (ca của mình)", round(res["refund"]) == 10000)

		# R19 tab "Đã trả" + trạng thái in phiếu trả (0.5.0)
		n19 = paid(A, [L(CF, 2)])
		res = ret(cashier, n19, {CF: 1})
		rn = res.get("return_name")
		ok("R19 return_order trả về mã chứng từ trả (để giao diện chuyển sang tab Đã trả)",
			bool(rn) and doc(rn).is_return and doc(rn).return_against == n19, str(res))
		returned_rows = as_user(cashier, P.get_orders, status="returned", limit=200)
		names_ret = {o["name"] for o in returned_rows}
		all_returns = all(cint(frappe.db.get_value("POS Invoice", n, "is_return")) for n in names_ret)
		paid_names = {o["name"] for o in as_user(cashier, P.get_orders, status="paid", limit=200)}
		ok("R19 tab Đã trả: chỉ chứng từ trả (có chứng từ vừa tạo, không có đơn gốc); tab Đã thanh toán không có chứng từ trả",
			rn in names_ret and n19 not in names_ret and all_returns and rn not in paid_names and n19 in paid_names)
		row = next((o for o in returned_rows if o["name"] == rn), {})
		ok("R19 thẻ chứng từ trả: đơn gốc, tiền hoàn âm, người trả, giờ trả, Chưa in",
			row.get("return_against") == n19 and round(flt(row.get("amount"))) == -30000 and row.get("custom_return_by") == cashier
			and row.get("return_by_name") and row.get("custom_return_at") and not cint(row.get("custom_receipt_printed")), str(row))
		summ = as_user(cashier, P.get_orders_summary)
		shift_pack = as_user(cashier, P.get_orders_shift)
		ok("R19 số đếm tab Đã trả = số chứng từ trả của ca (get_orders_summary + get_orders_shift dùng cho poll)",
			summ["counts"].get("returned") == len(names_ret) and {o["name"] for o in shift_pack.get("returns", [])} == names_ret,
			f"{summ['counts']} / {len(names_ret)}")
		dr = as_user(cashier, P.get_order_detail, rn)
		ok("R19 chi tiết chứng từ trả: món đã trả, tiền hoàn, lý do, người / giờ, đơn tham chiếu, Chưa in",
			dr["is_return"] and dr["return_against"] == n19 and len(dr["items"]) == 1 and abs(dr["items"][0]["qty"]) == 1
			and dr["return_reason"] and dr["return_by"] == cashier and dr["return_at"] and not dr["receipt_printed"], str(dr.get("items")))
		bad_k, _m = fails(kitchen, RA.mark_return_printed, rn, exc=frappe.PermissionError)
		bad_b, _m = fails(cashier_b, RA.mark_return_printed, rn, exc=frappe.DoesNotExistError)
		bad_o, _m = fails(cashier, RA.mark_return_printed, n19)
		ok("R19 ghi 'Đã in': pha chế bị từ chối, thu ngân chi nhánh khác không thấy, đơn gốc (không phải chứng từ trả) bị từ chối",
			bad_k and bad_b and bad_o)
		as_user(cashier, RA.mark_return_printed, rn)
		frappe.db.commit()
		printed_row = next((o for o in as_user(cashier, P.get_orders, status="returned", limit=200) if o["name"] == rn), {})
		orig_ret = next((r for r in as_user(cashier, P.get_order_detail, n19)["returns"] if r["name"] == rn), {})
		ok("R19 sau khi in: chứng từ 'Đã in' (danh sách, chi tiết, dòng chứng từ ở đơn gốc), có giờ + người in",
			cint(printed_row.get("custom_receipt_printed")) and as_user(cashier, P.get_order_detail, rn)["receipt_printed"]
			and orig_ret.get("printed") and frappe.db.get_value("POS Invoice", rn, "custom_receipt_printed_by") == cashier)
		ok("R19 thu ngân chi nhánh B không thấy chứng từ trả của A trong tab Đã trả",
			rn not in {o["name"] for o in as_user(cashier_b, P.get_orders, status="returned", limit=200)})
		hist = as_user(mgr_a, P.get_orders, status="returned", scope="history", from_date=nowdate(), to_date=nowdate(), limit=200)
		hsum = as_user(mgr_a, P.get_orders_summary, scope="history", from_date=nowdate(), to_date=nowdate())
		ok("R19 Lịch sử (quản lý): tab Đã trả có chứng từ, không có đơn gốc; đếm khớp",
			rn in {o["name"] for o in hist} and n19 not in {o["name"] for o in hist} and hsum["counts"].get("returned") == len(hist),
			f"{hsum['counts']} / {len(hist)}")

		# R18 đóng ca chi nhánh B. ERPNext commit trong lúc gộp -> thiết lập tạm phải khôi phục tay (finally), phiếu đóng ca dọn ở finally ngoài.
		nb2 = as_user(cashier_b, paid, B, [L(fxb["codes"]["STK"], 3)])
		ret(mgr_b, nb2, {fxb["codes"]["STK"]: 1})
		for n in (nb, nb2):
			if doc(n).custom_kitchen_status in ("Chưa làm", "Đã làm"):
				P._resolve_open_order(n, "Đã hoàn thành", "ZZTEST")
		frappe.db.commit()
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening

		prev_negative = frappe.db.get_single_value("Stock Settings", "allow_negative_stock")
		try:
			# Tồn thử ghi thẳng Bin (không có sổ kho) -> bút toán kho khi gộp cần cho phép âm TẠM THỜI.
			frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 1)
			frappe.db.set_value("Item", fxb["codes"]["STK"], "valuation_rate", 1000)
			frappe.db.set_value("Item", B["item"], "valuation_rate", 1000)
			ce = make_closing_entry_from_opening(frappe.get_doc("POS Opening Entry", B["opening"]))
			exp_cash = sum(flt(p.expected_amount) for p in ce.payment_reconciliation
				if frappe.db.get_value("Mode of Payment", p.mode_of_payment, "type") == "Cash")
			n_ret = sum(1 for x in ce.pos_invoices if x.is_return)
			ok("R18 đóng ca: gom cả 2 chứng từ trả; tiền mặt kỳ vọng = 10.000 + 30.000 - 10.000 - 10.000 = 20.000",
				n_ret == 2 and round(exp_cash) == 20000, f"chứng từ trả {n_ret} / tiền mặt {exp_cash}")
			unprinted = frappe.db.count("POS Invoice", {"pos_profile": B["pos_profile"], "is_return": 1, "custom_receipt_printed": 0})
			for p in ce.payment_reconciliation:
				p.closing_amount = p.expected_amount
			ce.flags.ignore_permissions = True
			ce.insert()
			ce.submit()
			cons = frappe.db.get_value("POS Invoice", nb2, "consolidated_invoice")
			rcons = frappe.db.get_value("POS Invoice", {"is_return": 1, "return_against": nb2}, "consolidated_invoice")
			si_ret = frappe.db.get_value("Sales Invoice", rcons, ["is_return", "return_against"], as_dict=True) if rcons else None
			ok("R18 chứng từ trả 'Chưa in' KHÔNG chặn đóng ca (như hóa đơn thường: in bắt buộc chỉ ở giao diện, không có chốt đóng ca)",
				unprinted == 2 and frappe.db.get_value("POS Closing Entry", ce.name, "docstatus") == 1, f"chưa in {unprinted}")
			ok("R18 gộp OK: credit note (Sales Invoice trả) trỏ hóa đơn hợp nhất của đơn gốc",
				bool(cons) and si_ret and si_ret.is_return and si_ret.return_against == cons, f"{cons} / {rcons} / {si_ret}")
			sle = flt(frappe.db.sql("""select sum(actual_qty) from `tabStock Ledger Entry` where item_code=%s and is_cancelled=0
				and voucher_type='Sales Invoice' and voucher_no in %s""", (fxb["codes"]["STK"], tuple({cons, rcons})))[0][0])
			ok("R18 sổ kho ròng STK = -(1 + 3) + (1 + 1) = -2", round(sle) == -2, str(sle))
		finally:
			# ERPNext commit trong lúc gộp -> không rollback được; phiếu đóng ca + Merge Log + Sales Invoice dọn ở finally ngoài.
			frappe.db.rollback()
			if cint(frappe.db.get_single_value("Stock Settings", "allow_negative_stock")) != cint(prev_negative):
				frappe.db.set_single_value("Stock Settings", "allow_negative_stock", cint(prev_negative))
				frappe.db.commit()
			closings.extend(frappe.get_all("POS Closing Entry", filters={"pos_opening_entry": B["opening"]}, pluck="name"))
	except Exception:
		ok("Lỗi ngoài dự kiến", False)
		traceback.print_exc()
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for e in users_made:
			frappe.clear_cache(user=e)
		for ce_name in closings:
			try:
				drop_closing(ce_name)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa dọn được phiếu đóng ca {ce_name} (hủy + xóa Merge Log / Sales Invoice tay): {str(ex)[:160]}")
		for s in shops:
			try:
				zz_test_shop("drop", s["tag"])
			except Exception as ex:  # noqa: BLE001
				print(f"WARN dọn quán thử {s['tag']}: {str(ex)[:120]}")
			try:
				zz_stock_fixture(s, action="drop")
			except Exception as ex:  # noqa: BLE001
				print(f"WARN dọn tồn thử {s['tag']}: {str(ex)[:120]}")
		if extra["lp"]:
			try:
				for n in frappe.get_all("Loyalty Point Entry", filters={"loyalty_program": extra["lp"]}, pluck="name"):
					retry(frappe.delete_doc, "Loyalty Point Entry", n, force=1, ignore_permissions=True)
				for n in frappe.get_all("Customer", filters={"loyalty_program": extra["lp"]}, pluck="name"):
					retry(frappe.delete_doc, "Customer", n, force=1, ignore_permissions=True)
				retry(frappe.delete_doc, "Loyalty Program", extra["lp"], force=1, ignore_permissions=True)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa xóa được Loyalty Program tạm {extra['lp']}: {str(ex)[:120]}")
		for e in [x for x in users_made if frappe.db.exists("User", x)]:
			try:
				for prof in frappe.get_all("POS Profile User", filters={"user": e}, pluck="name"):
					retry(frappe.db.delete, "POS Profile User", {"name": prof})
				for cn in frappe.get_all("Contact", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "Contact", cn, force=1, ignore_permissions=True)
				retry(frappe.delete_doc, "User", e, force=1, ignore_permissions=True)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa xóa được user {e}: {str(ex)[:100]}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
