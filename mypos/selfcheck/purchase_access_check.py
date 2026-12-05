def check_purchase_access():
	"""Quyền mua hàng của POS MANAGER + giới hạn chi nhánh + Loyalty Point Entry + workspace (mypos 0.5.0, docs/rules/roles.md §10).
	Ghi dữ liệu TẠM rồi dọn trong finally.

	    bench --site <site> execute mypos.selfcheck.purchase_access_check.check_purchase_access

	Chạy SAU migrate (after_migrate cấp PERMS + Custom Role). Tự dựng 2 chi nhánh thử A / B (test_shop, không mở ca) + mỗi bên Warehouse,
	Cost Center, tài khoản tiền mặt + Mode of Payment riêng; Supplier + món kho tạm. User tạm: Manager A, Manager B, Manager A2 (2 kho),
	System Manager, Cashier, Kitchen. User Permission của Manager như seed s26 (0.5.0).
	P1 ma trận quyền Custom DocPerm: POS MANAGER đúng danh sách (cancel / amend CHỈ Purchase Order, không delete ở đâu); Cashier / Kitchen
	   không có quyền trên các DocType mua / Loyalty Point Entry; System Manager có Read (+ Report PO).
	P2 Manager A tạo + submit chuỗi PO -> PR -> PI -> Payment Entry ở chi nhánh A; hook đầu phiếu tự điền Kho / Cost Center (dòng hàng không
	   còn Cost Center mặc định công ty).
	P3 chặn: PO dùng kho B, Payment Entry trả từ tài khoản / Mode of Payment của B -> lỗi quyền; Manager 2 kho, dòng hàng 2 kho, không chọn kho
	   đầu phiếu -> lỗi "Thiếu kho đầu phiếu".
	P4 Manager A không thấy (get_list) / không đọc (has_permission) PO / PR / PI / Payment Entry / Stock Entry của B (và ngược lại).
	   WARN: phiếu B do Admin tạo, trống đầu phiếu -> Manager A thấy trong danh sách (giới hạn đã biết); phiếu thật trống đầu phiếu trên site.
	P5 Manager A cancel + amend được PO; không cancel / delete được PR / PI / Payment Entry; không delete được PO.
	P6 Purchase Order Analysis: Manager A mở được và chỉ thấy PO của A; System Manager thấy A + B; Cashier / Kitchen không mở được.
	P7 Loyalty Point Entry: Manager A chỉ thấy dòng của hóa đơn chi nhánh A (danh sách + has_permission); dòng không có hóa đơn -> không thấy;
	   System Manager thấy hết.
	P8 workspace: MYPOS Manager / Admin có card Purchasing (5 link), Loyalty Point Entry, Purchase Order Analysis; Cashier / Kitchen không có.
	P9 System Manager đọc được PO / PR / PI / Payment Entry / Supplier / Loyalty Point Entry.
	P10 Loyalty Program: POS MANAGER chỉ Select + Read (không write / create / delete), Cashier / Kitchen không; workspace Manager có link ngay trước
	    Loyalty Point Entry; Manager mở danh sách + form (có / không Project) không lỗi quyền; sửa / tạo mới -> lỗi quyền.
	"""
	import time
	import traceback
	from collections import defaultdict

	import frappe
	from frappe.utils import add_days, nowdate

	from mypos.selfcheck.test_shop import zz_test_shop

	PREFIX = "zz.test.buy"
	POA = "Purchase Order Analysis"
	BUY = ("Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry")
	PTYPES = ("select", "read", "write", "create", "submit", "cancel", "amend", "delete", "report")
	_B = {"select", "read", "write", "create", "submit"}
	EXPECT_MANAGER = {
		"Purchase Order": _B | {"cancel", "amend", "report"},
		"Purchase Receipt": _B, "Purchase Invoice": _B, "Payment Entry": _B,
		"Stock Entry Type": {"select", "read"},
		"Supplier": {"read"}, "Supplier Group": {"read"}, "Buying Settings": {"read"}, "Bank Account": {"read"},
		"Loyalty Point Entry": {"read"},
	}
	EXPECT_ADMIN = {"Purchase Order": {"read", "report"}, "Purchase Receipt": {"read"}, "Purchase Invoice": {"read"},
		"Payment Entry": {"read"}, "Supplier": {"read"}, "Loyalty Point Entry": {"read"}}
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	results, users_made, shops = [], [], []
	made = defaultdict(list)  # doctype -> [name] (chứng từ có sổ: dọn bằng drop_voucher)
	plain = defaultdict(list)  # doctype -> [name] (bản ghi thường)
	raw = defaultdict(list)  # doctype -> [name] (db_insert thô: xóa bằng frappe.db.delete)
	warns = []

	def ok(cond, label, detail=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {label}" + (f" — {detail}" if detail and not cond else ""))

	def warn(msg):
		warns.append(msg)
		print(f"WARN {msg}")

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

	def blocked(user, fn):
		"""True nếu fn (chạy dưới user) bị chặn (PermissionError / ValidationError). Không để lại dữ liệu (rollback tới savepoint)."""
		frappe.db.savepoint("zz_buy_neg")
		try:
			as_user(user, fn)
			frappe.db.rollback(save_point="zz_buy_neg")
			return False, "không bị chặn"
		except (frappe.PermissionError, frappe.ValidationError) as e:
			frappe.db.rollback(save_point="zz_buy_neg")
			msgs = [str(m) for m in (frappe.local.message_log or [])]
			frappe.clear_last_message()
			frappe.local.message_log = []
			kind = "PermissionError" if isinstance(e, frappe.PermissionError) else "ValidationError"
			return True, f"{kind}: " + (str(e) or " ".join(msgs))[:200]

	def mkuser(label, roles):
		email = f"{PREFIX}.{label}.{frappe.generate_hash(length=5).lower()}@example.com"
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
			"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles]})
		u.flags.no_welcome_mail = True
		u.insert(ignore_permissions=True)
		users_made.append(email)
		return email

	def up(user, allow, value, applicable_for=None):
		frappe.get_doc({"doctype": "User Permission", "user": user, "allow": allow, "for_value": value,
			"apply_to_all_doctypes": 0 if applicable_for else 1, "applicable_for": applicable_for}).insert(ignore_permissions=True)

	frappe.set_user("Administrator")
	for _k in ("A", "B"):
		s = zz_test_shop("create", open_shift=False)
		if not s.get("ok"):
			for done in shops:
				zz_test_shop("drop", done["tag"])
			print(f"FAIL: không dựng được quán thử: {s.get('reason')}")
			print("KẾT QUẢ: 0/1 PASS")
			return None
		shops.append(s)
	try:
		company = shops[0]["company"]
		co = frappe.get_cached_value("Company", company, ["cost_center", "default_payable_account", "default_cash_account"], as_dict=True)
		payable = co.default_payable_account
		cc_root = frappe.db.get_value("Cost Center", {"company": company, "is_group": 1, "parent_cost_center": ["in", ["", None]]}, "name") \
			or frappe.db.get_value("Cost Center", {"company": company, "is_group": 1}, "name")
		wh_root = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["in", ["", None]]}, "name") \
			or frappe.db.get_value("Warehouse", {"company": company, "is_group": 1}, "name")
		cash_parent = frappe.db.get_value("Account", co.default_cash_account, "parent_account") if co.default_cash_account else \
			frappe.db.get_value("Account", {"company": company, "account_type": "Cash", "is_group": 1}, "name")
		t = shops[0]["tag"]
		item = f"{t}-BUY"
		frappe.get_doc({"doctype": "Item", "item_code": item, "item_name": f"{t} Hàng mua", "item_group": shops[0]["item_group"],
			"stock_uom": "Nos", "is_stock_item": 1, "is_purchase_item": 1, "is_sales_item": 0, "valuation_rate": 1000,
			"include_item_in_manufacturing": 0}).insert(ignore_permissions=True)
		plain["Item"].append(item)
		sgroup = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name") or frappe.db.get_value("Supplier Group", {}, "name")
		supplier = frappe.get_doc({"doctype": "Supplier", "supplier_name": f"{t} NCC", "supplier_group": sgroup}).insert(
			ignore_permissions=True).name
		plain["Supplier"].append(supplier)
		br = {}
		for k, s in zip(("A", "B", "A2"), shops + [shops[0]]):
			tag = f"{s['tag']}{'-2' if k == 'A2' else ''}"
			wh = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{tag}-WH", "parent_warehouse": wh_root,
				"company": company, "is_group": 0}).insert(ignore_permissions=True).name
			plain["Warehouse"].append(wh)
			if k == "A2":
				br[k] = {"wh": wh}
				continue
			cc = frappe.get_doc({"doctype": "Cost Center", "cost_center_name": f"{tag}-CC", "parent_cost_center": cc_root,
				"company": company, "is_group": 0}).insert(ignore_permissions=True).name
			plain["Cost Center"].append(cc)
			acc = frappe.get_doc({"doctype": "Account", "account_name": f"{tag} Cash", "parent_account": cash_parent, "company": company,
				"is_group": 0, "account_type": "Cash"}).insert(ignore_permissions=True).name
			plain["Account"].append(acc)
			mop = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": f"{tag} Cash MoP", "type": "Cash", "enabled": 1,
				"accounts": [{"company": company, "default_account": acc}]}).insert(ignore_permissions=True).name
			plain["Mode of Payment"].append(mop)
			br[k] = {"shop": s, "profile": s["pos_profile"], "branch": s["branch"], "wh": wh, "cc": cc, "acc": acc, "mop": mop}

		def manager_ups(u, b, extra_wh=None):
			up(u, "Branch", b["branch"])
			up(u, "POS Profile", b["profile"])
			for dt in ("Bin", "Stock Entry", "Stock Reconciliation", "Stock Ledger Entry", "Purchase Order", "Purchase Receipt", "Purchase Invoice"):
				up(u, "Warehouse", b["wh"], dt)
				if extra_wh and dt in ("Purchase Order", "Purchase Receipt", "Purchase Invoice"):
					up(u, "Warehouse", extra_wh, dt)
			for dt in ("GL Entry", "Sales Invoice", "Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry", "Stock Entry"):
				up(u, "Cost Center", b["cc"], dt)
			up(u, "Account", b["acc"], "GL Entry")
			for a in (b["acc"], payable):
				up(u, "Account", a, "Payment Entry")
			for dt in ("Payment Entry", "Purchase Invoice", "Purchase Order"):
				up(u, "Mode of Payment", b["mop"], dt)

		mgr = {}
		for k in ("A", "B"):
			mgr[k] = mkuser(f"mgr{k.lower()}", ["POS MANAGER"])
			manager_ups(mgr[k], br[k])
		mgr_a2 = mkuser("mgra2", ["POS MANAGER"])
		manager_ups(mgr_a2, br["A"], extra_wh=br["A2"]["wh"])
		sysmgr = mkuser("sysmgr", ["System Manager"])
		cashier = mkuser("cashier", ["POS CASHIER"])
		kitchen = mkuser("kitchen", ["POS KITCHEN"])
		frappe.db.commit()
		for u in users_made:
			frappe.clear_cache(user=u)

		# ---------------- P1 ma trận quyền
		def perm_flags(doctype, role):
			row = frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0}, list(PTYPES), as_dict=True)
			return {p for p in PTYPES if row and row.get(p)}

		for dt, want in EXPECT_MANAGER.items():
			got = perm_flags(dt, "POS MANAGER")
			ok(got == want, f"P1 POS MANAGER / {dt}: đúng {sorted(want)}", f"thực tế {sorted(got)}")
		for dt, want in EXPECT_ADMIN.items():
			got = perm_flags(dt, "System Manager")
			ok(want <= got and not ({"write", "create", "submit", "cancel", "delete"} & got),
				f"P1 System Manager / {dt}: có {sorted(want)}, không ghi", f"thực tế {sorted(got)}")
		for role in ("POS CASHIER", "POS KITCHEN"):
			leak = {dt: sorted(perm_flags(dt, role)) for dt in EXPECT_MANAGER if perm_flags(dt, role)}
			ok(not leak, f"P1 {role}: không có quyền nào trên DocType mua / Loyalty Point Entry", str(leak))

		# ---------------- P2 chuỗi mua hàng của Manager A
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
		from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice

		A, B = br["A"], br["B"]
		sched = add_days(nowdate(), 1)

		def new_po(wh, header=True, items_wh=None, cc=None):
			po = frappe.new_doc("Purchase Order")
			po.update({"supplier": supplier, "company": company, "transaction_date": nowdate(), "schedule_date": sched})
			if header:
				po.update({"set_warehouse": wh, "cost_center": cc})
			for w in items_wh or [wh]:
				po.append("items", {"item_code": item, "qty": 2, "rate": 10000, "schedule_date": sched, "warehouse": w})
			return po

		def chain(k):
			b = br[k]
			po = new_po(b["wh"], header=False)  # như form: chỉ chọn kho ở dòng, không chọn đầu phiếu -> hook điền
			po.insert()
			made["Purchase Order"].append(po.name)
			po.submit()
			pr = make_purchase_receipt(po.name)
			pr.insert()
			made["Purchase Receipt"].append(pr.name)
			pr.submit()
			pi = make_purchase_invoice(pr.name)
			pi.insert()
			made["Purchase Invoice"].append(pi.name)
			pi.submit()
			pe = get_payment_entry("Purchase Invoice", pi.name)
			pe.mode_of_payment, pe.paid_from = b["mop"], b["acc"]
			pe.reference_no, pe.reference_date = "ZZTEST", nowdate()
			pe.insert()
			made["Payment Entry"].append(pe.name)
			pe.submit()
			return {"po": po, "pr": pr, "pi": pi, "pe": pe}

		docs = {}
		for k in ("A", "B"):
			try:
				docs[k] = as_user(mgr[k], lambda k=k: chain(k))
				frappe.db.commit()
			except Exception as e:  # noqa: BLE001
				frappe.db.rollback()
				docs[k] = None
				ok(False, f"P2 Manager {k}: chuỗi PO -> PR -> PI -> Payment Entry", f"{type(e).__name__}: {str(e)[:200]} "
					f"{[str(m)[:160] for m in (frappe.local.message_log or [])][-2:]}")
				frappe.local.message_log = []
		da = docs.get("A")
		if da:
			ok(all(d.docstatus == 1 for d in da.values()), "P2 Manager A: PO -> PR -> PI -> Payment Entry đều đã submit",
				str({x: d.name for x, d in da.items()}))
			po, pr, pi, pe = da["po"], da["pr"], da["pi"], da["pe"]
			ok(po.set_warehouse == A["wh"] and po.cost_center == A["cc"] and all(i.cost_center == A["cc"] for i in po.items),
				"P2 hook: PO tự điền Kho + Cost Center đầu phiếu, dòng hàng = Cost Center chi nhánh",
				f"{po.set_warehouse} / {po.cost_center} / {[i.cost_center for i in po.items]}")
			ok(pr.set_warehouse == A["wh"] and pr.cost_center == A["cc"] and pi.cost_center == A["cc"] and pi.set_warehouse == A["wh"],
				"P2 PR / PI mang Kho + Cost Center chi nhánh A", f"PR {pr.set_warehouse}/{pr.cost_center} PI {pi.set_warehouse}/{pi.cost_center}")
			ok(pe.paid_from == A["acc"] and pe.paid_to == payable and pe.cost_center == A["cc"],
				"P2 Payment Entry: trả từ tài khoản chi nhánh A, vào tài khoản phải trả dùng chung, Cost Center A",
				f"{pe.paid_from} -> {pe.paid_to} / {pe.cost_center}")

		# ---------------- P3 chặn
		def po_wh_b():
			new_po(B["wh"], cc=A["cc"]).insert()

		res, why = blocked(mgr["A"], po_wh_b)
		ok(res and why.startswith("PermissionError"), "P3 Manager A tạo PO với kho của B -> bị chặn", why)

		def po_cc_b():
			p = new_po(A["wh"], cc=B["cc"])
			p.insert()
			p.submit()

		res, why = blocked(mgr["A"], po_cc_b)
		ok(res and why.startswith("PermissionError"), "P3 Manager A tạo / submit PO với Cost Center của B -> bị chặn", why)
		def standalone_pe(b, cc):
			def _f():
				p = frappe.get_doc({"doctype": "Payment Entry", "payment_type": "Pay", "company": company, "posting_date": nowdate(),
					"party_type": "Supplier", "party": supplier, "mode_of_payment": b["mop"], "paid_from": b["acc"], "paid_to": payable,
					"paid_amount": 1000, "received_amount": 1000, "cost_center": cc, "reference_no": "ZZTEST", "reference_date": nowdate()})
				p.insert()
			return _f

		res, why = blocked(mgr["A"], standalone_pe(A, A["cc"]))
		ok(not res, "P3 (đối chứng) Manager A lập Payment Entry trả NCC từ tài khoản A -> được", why)
		res, why = blocked(mgr["A"], standalone_pe(B, A["cc"]))
		ok(res and why.startswith("PermissionError"),
			"P3 Manager A trả tiền NCC từ tài khoản / Mode of Payment của B -> bị chặn (lỗi quyền)", why)

		def po_two_wh():
			new_po(A["wh"], header=False, items_wh=[A["wh"], br["A2"]["wh"]]).insert()

		res, why = blocked(mgr_a2, po_two_wh)
		ok(res and ("kho" in why.lower() or "warehouse" in why.lower()),
			"P3 Manager 2 kho: dòng hàng 2 kho, không chọn kho đầu phiếu -> lỗi thiếu kho đầu phiếu", why)

		# ---------------- P4 không thấy chứng từ chi nhánh khác
		# Stock Entry của mỗi chi nhánh (Admin tạo, đủ đầu phiếu)
		se = {}
		for k in ("A", "B"):
			d = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "purpose": "Material Receipt",
				"company": company, "to_warehouse": br[k]["wh"], "cost_center": br[k]["cc"],
				"items": [{"item_code": item, "qty": 1, "basic_rate": 1000, "t_warehouse": br[k]["wh"], "cost_center": br[k]["cc"]}]})
			d.insert(ignore_permissions=True)
			made["Stock Entry"].append(d.name)
			d.submit()
			se[k] = d.name
		frappe.db.commit()
		for me, other in (("A", "B"), ("B", "A")):
			mine, theirs = docs.get(me), docs.get(other)
			if not (mine and theirs):
				ok(False, f"P4 Manager {me}: thiếu dữ liệu chuỗi mua của {me} / {other}")
				continue
			for key, dt in (("po", "Purchase Order"), ("pr", "Purchase Receipt"), ("pi", "Purchase Invoice"), ("pe", "Payment Entry")):
				seen = set(as_user(mgr[me], lambda dt=dt: frappe.get_list(dt, pluck="name", limit_page_length=0)))
				can_read = as_user(mgr[me], lambda dt=dt, n=theirs[key].name: bool(frappe.has_permission(dt, "read", doc=n)))
				ok(mine[key].name in seen and theirs[key].name not in seen and not can_read,
					f"P4 Manager {me} / {dt}: thấy của {me}, không thấy / không mở được của {other}",
					f"thấy {sorted(seen & {mine[key].name, theirs[key].name})}, đọc của {other} = {can_read}")
			seen = set(as_user(mgr[me], lambda: frappe.get_list("Stock Entry", pluck="name", limit_page_length=0)))
			can_read = as_user(mgr[me], lambda n=se[other]: bool(frappe.has_permission("Stock Entry", "read", doc=n)))
			ok(se[me] in seen and se[other] not in seen and not can_read,
				f"P4 Manager {me} / Stock Entry: thấy của {me}, không thấy / không mở được của {other}")
		# phiếu B do Admin tạo, trống đầu phiếu (Admin không qua hook) -> giới hạn đã biết
		blank_po = new_po(B["wh"], header=False)
		blank_po.flags.ignore_permissions = True
		blank_po.insert()
		plain["Purchase Order"].append(blank_po.name)
		frappe.db.commit()
		listed = blank_po.name in as_user(mgr["A"], lambda: frappe.get_list("Purchase Order", pluck="name", limit_page_length=0))
		readable = as_user(mgr["A"], lambda: bool(frappe.has_permission("Purchase Order", "read", doc=blank_po.name)))
		ok(not readable, "P4 PO của B trống đầu phiếu (Admin tạo): Manager A KHÔNG mở được (Frappe kiểm dòng hàng)")
		if listed:
			warn(f"P4 PO trống đầu phiếu của B ({blank_po.name}, Admin tạo) hiện trong DANH SÁCH của Manager A (Strict = 0, danh sách chỉ lọc "
				"đầu phiếu). Hook chỉ áp cho user bị User Permission; Admin tạo phiếu cho chi nhánh phải điền Kho + Cost Center đầu phiếu.")
		for dt, fields in (("Purchase Order", ("set_warehouse", "cost_center")), ("Purchase Receipt", ("set_warehouse", "cost_center")),
				("Purchase Invoice", ("cost_center",)), ("Payment Entry", ("cost_center",))):
			cond = " OR ".join(f"IFNULL(`{f}`, '') = ''" for f in fields)
			n = frappe.db.sql(f"SELECT COUNT(*) FROM `tab{dt}` WHERE docstatus < 2 AND ({cond}) AND name NOT IN %(mine)s",
				{"mine": [blank_po.name] + made[dt] or ["-"]})[0][0]
			if n:
				warn(f"P4 site có {n} {dt} (nháp / đã submit) trống {'/'.join(fields)}: Manager mọi chi nhánh thấy trong danh sách / report")
		n = frappe.db.sql("""SELECT COUNT(*) FROM `tabStock Entry` WHERE docstatus < 2 AND IFNULL(from_warehouse, '') = ''
			AND IFNULL(to_warehouse, '') = '' AND name NOT IN %(mine)s""", {"mine": made["Stock Entry"] or ["-"]})[0][0]
		if n:
			warn(f"P4 site có {n} Stock Entry trống cả kho nguồn / đích đầu phiếu: Manager mọi chi nhánh thấy trong danh sách")

		# ---------------- P5 cancel / amend chỉ PO
		def cancel_amend_po():
			p = new_po(A["wh"], cc=A["cc"])
			p.insert()
			made["Purchase Order"].append(p.name)
			p.submit()
			p.cancel()
			amended = frappe.copy_doc(p)
			amended.amended_from = p.name
			amended.insert()
			plain["Purchase Order"].append(amended.name)
			return p, amended

		try:
			p_c, p_a = as_user(mgr["A"], cancel_amend_po)
			frappe.db.commit()
			ok(p_c.docstatus == 2 and p_a.amended_from == p_c.name, "P5 Manager A cancel + amend được Purchase Order",
				f"{p_c.name} docstatus {p_c.docstatus} -> {p_a.name}")
		except Exception as e:  # noqa: BLE001
			frappe.db.rollback()
			ok(False, "P5 Manager A cancel + amend được Purchase Order", f"{type(e).__name__}: {str(e)[:160]}")
		if da:
			for key, dt in (("pr", "Purchase Receipt"), ("pi", "Purchase Invoice"), ("pe", "Payment Entry"), ("po", "Purchase Order")):
				n = da[key].name
				can_cancel = as_user(mgr["A"], lambda dt=dt, n=n: bool(frappe.has_permission(dt, "cancel", doc=n)))
				can_delete = as_user(mgr["A"], lambda dt=dt, n=n: bool(frappe.has_permission(dt, "delete", doc=n)))
				want_cancel = dt == "Purchase Order"
				ok(can_cancel == want_cancel and not can_delete,
					f"P5 Manager A / {dt}: cancel {'được' if want_cancel else 'KHÔNG'}, delete KHÔNG",
					f"cancel {can_cancel}, delete {can_delete}")

		# ---------------- P6 Purchase Order Analysis
		from frappe.desk.query_report import get_report_doc
		from frappe.desk.query_report import run as qr_run

		def can_open(user):
			def _f():
				try:
					get_report_doc(POA)
					return True
				except frappe.PermissionError:
					frappe.clear_last_message()
					return False

			return as_user(user, _f)

		def poa_orders(user):
			res = as_user(user, lambda: qr_run(POA, filters={"company": company, "from_date": add_days(nowdate(), -1),
				"to_date": nowdate()}, ignore_prepared_report=True))
			return {r.get("purchase_order") for r in res.get("result") or [] if isinstance(r, dict)}

		for u, label, want in ((mgr["A"], "Manager A", True), (sysmgr, "System Manager", True), (cashier, "Cashier", False),
				(kitchen, "Kitchen", False)):
			got = can_open(u)
			ok(got == want, f"P6 {label} {'mở được' if want else 'KHÔNG mở được'} {POA}", f"thực tế {got}")
		if docs.get("A") and docs.get("B"):
			pa, pb = docs["A"]["po"].name, docs["B"]["po"].name
			seen = poa_orders(mgr["A"])
			ok(pa in seen and pb not in seen, f"P6 {POA}: Manager A thấy PO của A, không thấy PO của B", str(sorted(seen & {pa, pb})))
			seen = poa_orders(sysmgr)
			ok(pa in seen and pb in seen, f"P6 {POA}: System Manager thấy PO của A và B", str(sorted(seen & {pa, pb})))

		# ---------------- P7 Loyalty Point Entry (bản ghi thô chỉ để kiểm quyền: POS Invoice + Loyalty Point Entry, xóa ở finally)
		lpe = {}
		for k in ("A", "B", "none"):
			inv = None
			if k != "none":
				inv = f"ZZTEST-LPE-INV-{k}-{frappe.generate_hash(length=6)}"
				frappe.get_doc({"doctype": "POS Invoice", "name": inv, "pos_profile": br[k]["profile"], "company": company,
					"customer": br[k]["shop"]["walk_in"], "posting_date": nowdate(), "docstatus": 1}).db_insert()
				raw["POS Invoice"].append(inv)
			name = f"ZZTEST-LPE-{k}-{frappe.generate_hash(length=6)}"
			frappe.get_doc({"doctype": "Loyalty Point Entry", "name": name, "customer": shops[0]["walk_in"], "company": company,
				"invoice_type": "POS Invoice" if inv else None, "invoice": inv, "loyalty_points": 10, "posting_date": nowdate(),
				"expiry_date": add_days(nowdate(), 30)}).db_insert()
			raw["Loyalty Point Entry"].append(name)
			lpe[k] = name
		frappe.db.commit()
		for me, other in (("A", "B"), ("B", "A")):
			seen = set(as_user(mgr[me], lambda: frappe.get_list("Loyalty Point Entry", pluck="name", limit_page_length=0)))
			read_other = as_user(mgr[me], lambda n=lpe[other]: bool(frappe.has_permission("Loyalty Point Entry", "read", doc=n)))
			read_mine = as_user(mgr[me], lambda n=lpe[me]: bool(frappe.has_permission("Loyalty Point Entry", "read", doc=n)))
			ok(lpe[me] in seen and lpe[other] not in seen and lpe["none"] not in seen and read_mine and not read_other,
				f"P7 Loyalty Point Entry: Manager {me} thấy dòng của {me}, không thấy của {other} / dòng không có hóa đơn",
				f"thấy {sorted(seen & set(lpe.values()))}, đọc của {me} {read_mine} / {other} {read_other}")
		seen = set(as_user(sysmgr, lambda: frappe.get_list("Loyalty Point Entry", pluck="name", limit_page_length=0)))
		ok(set(lpe.values()) <= seen, "P7 Loyalty Point Entry: System Manager thấy mọi dòng", str(sorted(seen & set(lpe.values()))))
		for u, label in ((cashier, "Cashier"), (kitchen, "Kitchen")):
			ok(not as_user(u, lambda: bool(frappe.has_permission("Loyalty Point Entry", "read"))), f"P7 {label} không đọc được Loyalty Point Entry")

		# ---------------- P8 workspace
		def ws_links(ws):
			if not frappe.db.exists("Workspace", ws):
				return None, {}
			cards, cur = {}, None
			for l in frappe.get_doc("Workspace", ws).links:
				if l.type == "Card Break":
					cur = l.label
					cards[cur] = []
				elif cur:
					cards[cur].append(l.link_to)
			return {x for v in cards.values() for x in v}, cards

		purchasing = ["Purchase Order", "Purchase Receipt", "Purchase Invoice", "Payment Entry", "Supplier"]
		for ws in ("MYPOS Manager", "MYPOS Admin"):
			all_links, cards = ws_links(ws)
			ok(cards.get("Purchasing") == purchasing and "Loyalty Point Entry" in (cards.get("Menu & Promotions") or [])
				and POA in (cards.get("Reports") or []),
				f"P8 {ws}: card Purchasing (5 link), Loyalty Point Entry ở Menu & Promotions, {POA} ở Reports",
				str({c: cards.get(c) for c in ("Purchasing", "Menu & Promotions", "Reports")}))
		for ws in ("MYPOS Cashier", "MYPOS Kitchen"):
			all_links, _cards = ws_links(ws)
			leak = (all_links or set()) & set(purchasing + ["Loyalty Point Entry", POA])
			ok(not leak, f"P8 {ws}: không có link mua hàng / Loyalty / {POA}", str(leak))
		for u, label in ((cashier, "Cashier"), (kitchen, "Kitchen")):
			leak = [dt for dt in BUY + ("Supplier",) if as_user(u, lambda dt=dt: bool(frappe.has_permission(dt, "read")))]
			ok(not leak, f"P8 {label}: không đọc được chứng từ mua / Supplier (URL bị chặn)", str(leak))

		# ---------------- P9 System Manager
		for dt in BUY + ("Supplier", "Loyalty Point Entry"):
			ok(as_user(sysmgr, lambda dt=dt: bool(frappe.has_permission(dt, "read"))), f"P9 System Manager đọc được {dt}")
		if da:
			ok(as_user(sysmgr, lambda: bool(frappe.has_permission("Purchase Order", "read", doc=da["po"].name))),
				"P9 System Manager mở được PO của chi nhánh A")

		# ---------------- P10 Loyalty Program: Manager CHỈ XEM (S R, không W / C / D), có link ở workspace Manager (2026-12-05)
		got = perm_flags("Loyalty Program", "POS MANAGER")
		ok(got == {"select", "read"}, "P10 POS MANAGER / Loyalty Program: đúng ['read', 'select'] (không write / create / delete)",
			f"thực tế {sorted(got)}")
		for role in ("POS CASHIER", "POS KITCHEN"):
			ok(not perm_flags("Loyalty Program", role), f"P10 {role}: không có quyền trên Loyalty Program")
		_all, mcards = ws_links("MYPOS Manager")
		menu = mcards.get("Menu & Promotions") or []
		ok("Loyalty Program" in menu and "Loyalty Point Entry" in menu
			and menu.index("Loyalty Program") + 1 == menu.index("Loyalty Point Entry"),
			"P10 MYPOS Manager: Loyalty Program ngay trước Loyalty Point Entry (Menu & Promotions)", str(menu))
		_all, acards = ws_links("MYPOS Admin")
		ok({"Loyalty Program", "Loyalty Point Entry"} <= set(acards.get("Menu & Promotions") or []),
			"P10 MYPOS Admin: có Loyalty Program + Loyalty Point Entry", str(acards.get("Menu & Promotions")))
		project = frappe.get_doc({"doctype": "Project", "project_name": f"{t} PRJ", "company": company}).insert(ignore_permissions=True).name
		plain["Project"].append(project)
		expense = frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 0}, "name")
		cgroup = frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
		terr = frappe.db.get_value("Territory", {"is_group": 0}, "name")
		lps = {}
		for key, prj in (("plain", None), ("project", project)):
			lp = frappe.get_doc({"doctype": "Loyalty Program", "loyalty_program_name": f"{t} LP {key}", "loyalty_program_type": "Single Tier Program",
				"from_date": nowdate(), "customer_group": cgroup, "customer_territory": terr, "company": company, "conversion_factor": 1,
				"expiry_duration": 30, "expense_account": expense, "cost_center": A["cc"], "project": prj,
				"collection_rules": [{"tier_name": "ZZ", "min_spent": 0, "collection_factor": 1000}]}).insert(ignore_permissions=True)
			plain["Loyalty Program"].append(lp.name)
			lps[key] = lp.name
		frappe.db.commit()

		def open_form(name):
			from frappe.desk.form.load import getdoc

			frappe.local.message_log = []
			try:
				getdoc("Loyalty Program", name)
				msgs = [str(m) for m in (frappe.local.message_log or []) if "does not have" in str(m) or "Not permitted" in str(m)]
				return not msgs, " ".join(msgs)[:200]
			except Exception as e:  # noqa: BLE001
				msgs = [str(m)[:160] for m in (frappe.local.message_log or [])]
				frappe.local.message_log = []
				return False, f"{type(e).__name__}: {e} {msgs}"[:240]

		seen = set(as_user(mgr["A"], lambda: frappe.get_list("Loyalty Program", pluck="name", limit_page_length=0)))
		ok(set(lps.values()) <= seen, "P10 Manager A: danh sách Loyalty Program mở được, thấy chương trình", str(sorted(seen & set(lps.values()))))
		for key, name in lps.items():
			good, why = as_user(mgr["A"], lambda name=name: open_form(name))
			ok(good, f"P10 Manager A mở form Loyalty Program ({'có Project' if key == 'project' else 'không Project'}) không lỗi quyền", why)

		def edit_lp():
			d = frappe.get_doc("Loyalty Program", lps["plain"])
			d.conversion_factor = 2
			d.save()

		def new_lp():
			frappe.get_doc({"doctype": "Loyalty Program", "loyalty_program_name": f"{t} LP new", "loyalty_program_type": "Single Tier Program",
				"from_date": nowdate(), "company": company, "conversion_factor": 1,
				"collection_rules": [{"tier_name": "ZZ", "min_spent": 0, "collection_factor": 1000}]}).insert()

		for fn, label in ((edit_lp, "sửa"), (new_lp, "tạo mới")):
			res, why = blocked(mgr["A"], fn)
			ok(res and why.startswith("PermissionError"), f"P10 Manager A {label} Loyalty Program -> lỗi quyền", why)
		ok(as_user(mgr["A"], lambda: not frappe.has_permission("Loyalty Program", "delete", doc=lps["plain"])),
			"P10 Manager A không có quyền xóa Loyalty Program")
		for u, label in ((cashier, "Cashier"), (kitchen, "Kitchen")):
			ok(not as_user(u, lambda: bool(frappe.has_permission("Loyalty Program", "read"))), f"P10 {label} không đọc được Loyalty Program")
	except Exception:
		ok(False, "Lỗi ngoài dự kiến")
		traceback.print_exc()
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for e in users_made:
			frappe.clear_cache(user=e)

		def drop_voucher(dt, name):
			if not frappe.db.exists(dt, name):
				return
			d = frappe.get_doc(dt, name)
			if d.docstatus == 1:
				d.flags.ignore_permissions = True
				d.flags.ignore_links = True
				d.cancel()
			for ledger in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry"):
				frappe.db.delete(ledger, {"voucher_type": dt, "voucher_no": name})
			for rv in frappe.get_all("Repost Item Valuation", filters={"voucher_no": name}, pluck="name"):
				frappe.delete_doc("Repost Item Valuation", rv, force=1, ignore_permissions=True)
			frappe.delete_doc(dt, name, force=1, ignore_permissions=True)

		for dt in ("Payment Entry", "Purchase Invoice", "Purchase Receipt", "Stock Entry", "Purchase Order"):
			names = made[dt] + (plain.pop(dt, []) if dt == "Purchase Order" else [])
			for n in reversed(names):  # PO: bản amend / nháp trước, PO đã hủy / đã submit sau
				try:
					retry(drop_voucher, dt, n)
				except Exception as e:  # noqa: BLE001
					frappe.db.rollback()
					print(f"WARN chưa dọn được {dt} {n}: {str(e)[:120]}")
		try:
			for dt, names in raw.items():
				for n in names:
					frappe.db.delete(dt, {"name": n})
			frappe.db.delete("Stock Ledger Entry", {"item_code": ["in", plain["Item"] or ["-"]]})
			frappe.db.delete("Bin", {"item_code": ["in", plain["Item"] or ["-"]]})
			frappe.db.commit()
		except Exception as e:  # noqa: BLE001
			frappe.db.rollback()
			print(f"WARN chưa dọn bản ghi thô: {str(e)[:120]}")
		for dt in ("Loyalty Program", "Project", "Mode of Payment", "Account", "Item", "Supplier", "Warehouse", "Cost Center"):
			for n in plain.get(dt, []):
				if frappe.db.exists(dt, n):
					try:
						retry(frappe.delete_doc, dt, n, force=1, ignore_permissions=True)
					except Exception as e:  # noqa: BLE001
						frappe.db.rollback()
						print(f"WARN chưa xóa được {dt} {n} (xóa tay): {str(e)[:120]}")
		for s in shops:
			try:
				zz_test_shop("drop", s["tag"])
			except Exception as ex:  # noqa: BLE001
				print(f"WARN dọn quán thử {s['tag']}: {str(ex)[:120]}")
		for e in [x for x in users_made if frappe.db.exists("User", x)]:
			try:
				for u_p in frappe.get_all("User Permission", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "User Permission", u_p, force=1, ignore_permissions=True)
				for c in frappe.get_all("Contact", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "Contact", c, force=1, ignore_permissions=True)
				retry(frappe.delete_doc, "User", e, force=1, ignore_permissions=True)
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa xóa được user {e}: {str(ex)[:100]}")
		print(f"Cảnh báo (WARN): {len(warns)}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
