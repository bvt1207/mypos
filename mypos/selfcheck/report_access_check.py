def check_report_access():
	"""Card "Reports" + quyền mở report + giới hạn theo chi nhánh (mypos 0.4.0, docs/rules/reports.md). Ghi dữ liệu TẠM rồi dọn.

	    bench --site <site> execute mypos.selfcheck.report_access_check.check_report_access

	Chạy SAU migrate (after_migrate tạo Custom Role + quyền PERMS). Tự dựng 2 "chi nhánh" thử A / B (không dựa vào dữ liệu thật):
	  2 quán thử (test_shop: Branch, POS Profile, ca mở) + mỗi bên Cost Center, Warehouse, tài khoản doanh thu riêng, 1 món tồn kho tạm;
	  dữ liệu: 1 POS Invoice đã thu tiền (POS Register), 1 Stock Reconciliation (Stock Ledger / Bin / tồn dự kiến), 1 Sales Invoice
	  (GL Entry trên TK doanh thu + Cost Center chi nhánh -> General Ledger / Gross Profit).
	  User tạm: Manager A, Manager B (CHỈ POS MANAGER + User Permission như seed s26), System Manager, Cashier, Kitchen.
	R1 workspace: MYPOS Manager card Reports = POS Shift Report / POS Register / Stock Ledger / Stock Projected Qty / General Ledger / Gross Profit /
	   Purchase Order Analysis (0.5.0),
	   link "Stock Projected Qty" trỏ report bọc "Branch Stock Projected Qty"; MYPOS Admin = 5 report CHUẨN; Cashier / Kitchen không có link Report.
	R2 Custom Role: POS MANAGER có ở POS Register / Stock Ledger / General Ledger / Gross Profit, KHÔNG có ở Stock Projected Qty chuẩn.
	R3 ma trận mở report (`query_report.get_report_doc`, cùng kiểm tra với URL): Manager 5 (gồm report bọc), bị chặn ở Stock Projected Qty
	   chuẩn và Trial Balance; System Manager 6; Cashier / Kitchen 0.
	R4 Manager A thấy dữ liệu A, KHÔNG thấy dữ liệu B ở 5 report (kể cả khi cố lọc sang B) và ở danh sách GL Entry / Sales Invoice /
	   Stock Ledger Entry / Bin; Manager B ngược lại; System Manager thấy cả A và B.
	R6 report bọc Branch Stock Projected Qty: bộ lọc trùng report chuẩn (so fieldname với file .js gốc của ERPNext); kết quả trùng report chuẩn
	   cùng kho (System Manager: bọc = chuẩn; Manager 1 kho không chọn kho = chuẩn lọc kho đó) — so từng dòng + tổng projected_qty;
	   Manager không có User Permission kho -> 0 dòng.
	R5 cảnh báo (WARN, không FAIL): Sales Invoice đã submit có cost_center / pos_profile trống (lọt qua User Permission vì Strict = 0);
	   user POS MANAGER thật thiếu User Permission bắt buộc (roles.md §1).
	"""
	import time
	import traceback
	from collections import defaultdict

	import frappe
	from frappe.utils import add_days, flt, nowdate

	from mypos.mypos.api import pos_api as P
	from mypos.selfcheck.test_shop import zz_test_shop

	WRAP = "Branch Stock Projected Qty"  # report bọc; hiển thị "Stock Projected Qty"
	SHIFT = "POS Shift Report"  # report của mypos (kiểm chi tiết: pos_shift_report_check)
	POA = "Purchase Order Analysis"  # 0.5.0; phạm vi chi nhánh kiểm ở purchase_access_check (P6)
	LABELS = [SHIFT, "POS Register", "Stock Ledger", "Stock Projected Qty", "General Ledger", "Gross Profit", POA]
	MGR_REPORTS = [SHIFT, "POS Register", "Stock Ledger", WRAP, "General Ledger", "Gross Profit", POA]
	STD_REPORTS = [SHIFT, "POS Register", "Stock Ledger", "Stock Projected Qty", "General Ledger", "Gross Profit", POA]
	ADMIN_REPORTS = STD_REPORTS + [WRAP]  # System Manager mở được cả bản bọc (card Admin chỉ có bản chuẩn)
	OUTSIDE = "Trial Balance"
	PREFIX = "zz.test.rep"
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	results, users_made, shops = [], [], []
	made = {"si": [], "sr": [], "items": [], "wh": [], "acc": [], "cc": []}
	original_user = frappe.session.user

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

	def can_open(user, report):
		from frappe.desk.query_report import get_report_doc

		def _f():
			try:
				get_report_doc(report)
				return True
			except frappe.PermissionError:
				frappe.clear_last_message()
				return False

		return as_user(user, _f)

	def run_rows(user, report, filters):
		from frappe.desk.query_report import run

		def _f():
			res = run(report, filters=filters, ignore_prepared_report=True)
			cols = [c.get("fieldname") if isinstance(c, dict) else None for c in res.get("columns") or []]
			out = []
			for r in res.get("result") or []:
				if isinstance(r, dict):
					out.append(r)
				elif isinstance(r, (list, tuple)):
					out.append({cols[i]: v for i, v in enumerate(r) if i < len(cols) and cols[i]})
			return out

		return as_user(user, _f)

	def values_in(rows):
		return {str(v) for r in rows for v in r.values() if v not in (None, "")}

	def mkuser(label, roles):
		email = f"{PREFIX}.{label}.{frappe.generate_hash(length=5).lower()}@example.com"
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
			"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles]})
		u.flags.no_welcome_mail = True
		u.insert(ignore_permissions=True)
		users_made.append(email)
		return email

	frappe.set_user("Administrator")
	# ERPNext 16.61 chặn MỘT Cashier mở ca ở 2 POS Profile cùng lúc ("Cashier is currently assigned to another POS"):
	# quán A mở ca bằng Administrator (test_shop), quán B không mở ca ở đây — thu ngân tạm của B tự mở ca bên dưới.
	for _k in ("A", "B"):
		s = zz_test_shop("create", open_shift=(_k == "A"))
		if not s.get("ok"):
			for done in shops:
				zz_test_shop("drop", done["tag"])
			print(f"SKIP: {s.get('reason')}")
			print("KẾT QUẢ: SKIP")
			return None
		shops.append(s)
	try:
		company = shops[0]["company"]
		abbr = frappe.get_cached_value("Company", company, "abbr")
		cc_root = frappe.db.get_value("Cost Center", {"company": company, "is_group": 1, "parent_cost_center": ["in", ["", None]]}, "name") \
			or frappe.db.get_value("Cost Center", {"company": company, "is_group": 1}, "name")
		wh_root = frappe.db.get_value("Warehouse", {"company": company, "is_group": 1, "parent_warehouse": ["in", ["", None]]}, "name") \
			or frappe.db.get_value("Warehouse", {"company": company, "is_group": 1}, "name")
		income_parent = frappe.db.get_value("Account", frappe.get_cached_value("Company", company, "default_income_account"), "parent_account")
		t = shops[0]["tag"]
		stock_item = f"{t}-STK"
		frappe.get_doc({"doctype": "Item", "item_code": stock_item, "item_name": f"{t} Hàng kho", "item_group": shops[0]["item_group"],
			"stock_uom": "Nos", "is_stock_item": 1, "is_sales_item": 1, "valuation_rate": 1000,
			"include_item_in_manufacturing": 0}).insert(ignore_permissions=True)
		made["items"].append(stock_item)
		br = {}
		for k, s in zip(("A", "B"), shops):
			cc = frappe.get_doc({"doctype": "Cost Center", "cost_center_name": f"{s['tag']}-CC", "parent_cost_center": cc_root,
				"company": company, "is_group": 0}).insert(ignore_permissions=True).name
			made["cc"].append(cc)
			wh = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": f"{s['tag']}-WH", "parent_warehouse": wh_root,
				"company": company, "is_group": 0}).insert(ignore_permissions=True).name
			made["wh"].append(wh)
			acc = frappe.get_doc({"doctype": "Account", "account_name": f"{s['tag']} Sales", "parent_account": income_parent,
				"company": company, "is_group": 0, "account_type": "Income Account"}).insert(ignore_permissions=True).name
			made["acc"].append(acc)
			br[k] = {"shop": s, "cc": cc, "wh": wh, "acc": acc, "profile": s["pos_profile"]}
		# thu ngân tạm của B (cũng là user "Cashier" của ma trận R3): thuộc Applicable for Users của profile B, mở ca B
		cashier = mkuser("cashier", ["POS CASHIER"])
		prof_b = frappe.get_doc("POS Profile", br["B"]["profile"])
		prof_b.append("applicable_for_users", {"user": cashier, "default": 1})
		prof_b.save(ignore_permissions=True)
		sb = br["B"]["shop"]
		frappe.get_doc({"doctype": "POS Opening Entry", "period_start_date": frappe.utils.now_datetime(), "posting_date": nowdate(),
			"company": company, "pos_profile": br["B"]["profile"], "user": cashier,
			"balance_details": [{"mode_of_payment": sb["mop_cash"], "opening_amount": 0}]}).insert(ignore_permissions=True).submit()
		frappe.db.commit()
		frappe.clear_cache(user=cashier)
		br["A"]["seller"], br["B"]["seller"] = "Administrator", cashier

		# dữ liệu từng chi nhánh
		for k, b in br.items():
			s = b["shop"]

			def _sell(s=s):
				r = P.create_draft_order([{"item_code": s["item"], "qty": 1, "options": []}], "Take Away", customer_name=s["walk_in"],
					mode_of_payment=s["mop_cash"], branch_name=s["branch"], price_list=s["price_list"])
				P.pay_cash(r["invoice_name"])
				return r["invoice_name"]

			b["pos_invoice"] = as_user(b["seller"], _sell)
			frappe.db.commit()
			sr = frappe.get_doc({"doctype": "Stock Reconciliation", "company": company, "purpose": "Stock Reconciliation",
				"items": [{"item_code": stock_item, "warehouse": b["wh"], "qty": 5, "valuation_rate": 1000}],
				"cost_center": b["cc"]})
			sr.insert(ignore_permissions=True)
			sr.submit()
			made["sr"].append(sr.name)
			si = frappe.get_doc({"doctype": "Sales Invoice", "company": company, "customer": s["walk_in"], "posting_date": nowdate(),
				"due_date": nowdate(), "cost_center": b["cc"], "pos_profile": b["profile"], "selling_price_list": s["price_list"],
				"items": [{"item_code": s["item"], "qty": 1, "rate": 10000, "income_account": b["acc"], "cost_center": b["cc"]}]})
			si.flags.ignore_permissions = True
			si.insert()
			si.submit()
			made["si"].append(si.name)
			b["si"] = si.name
			frappe.db.commit()

		# user tạm
		mgr = {}
		for k, b in br.items():
			u = mkuser(f"mgr{k.lower()}", ["POS MANAGER"])
			ups = [("Branch", b["shop"]["branch"], None), ("POS Profile", b["profile"], None), ("Account", b["acc"], "GL Entry")]
			ups += [("Warehouse", b["wh"], dt) for dt in ("Bin", "Stock Ledger Entry", "Stock Entry", "Stock Reconciliation")]
			ups += [("Cost Center", b["cc"], dt) for dt in ("GL Entry", "Sales Invoice")]
			for allow, val, app in ups:
				frappe.get_doc({"doctype": "User Permission", "user": u, "allow": allow, "for_value": val,
					"apply_to_all_doctypes": 0 if app else 1, "applicable_for": app}).insert(ignore_permissions=True)
			mgr[k] = u
		sysmgr = mkuser("sysmgr", ["System Manager"])
		kitchen = mkuser("kitchen", ["POS KITCHEN"])
		frappe.db.commit()
		for u in users_made:
			frappe.clear_cache(user=u)

		# R1 workspace
		def report_links(ws, field="link_to"):
			return [l.get(field) for l in frappe.get_doc("Workspace", ws).links if l.type == "Link" and l.link_type == "Report"] \
				if frappe.db.exists("Workspace", ws) else None

		ok(report_links("MYPOS Manager") == MGR_REPORTS and report_links("MYPOS Manager", "label") == LABELS,
			"R1 MYPOS Manager: 7 link (POS Shift Report + 5 + Purchase Order Analysis), nhãn chuẩn, Stock Projected Qty -> bản bọc",
			f"{report_links('MYPOS Manager')} / {report_links('MYPOS Manager', 'label')}")
		ok(report_links("MYPOS Admin") == STD_REPORTS and report_links("MYPOS Admin", "label") == LABELS,
			"R1 MYPOS Admin: POS Shift Report + 5 report CHUẨN + Purchase Order Analysis (không có bản bọc)", str(report_links("MYPOS Admin")))
		for ws in ("MYPOS Cashier", "MYPOS Kitchen"):
			ok(report_links(ws) == [], f"R1 {ws}: không có link Report", str(report_links(ws)))

		# R2 Custom Role
		def cr_roles(report):
			name = frappe.db.get_value("Custom Role", {"report": report}, "name")
			return {r.role for r in frappe.get_doc("Custom Role", name).roles} if name else set()

		for rep in ("POS Register", "Stock Ledger", "General Ledger", "Gross Profit", POA):
			ok({"POS MANAGER", "System Manager"} <= cr_roles(rep), f"R2 Custom Role {rep} có POS MANAGER + System Manager", str(sorted(cr_roles(rep))))
		ok("POS MANAGER" not in cr_roles("Stock Projected Qty") and "System Manager" in cr_roles("Stock Projected Qty"),
			"R2 Stock Projected Qty chuẩn: chỉ System Manager (không POS MANAGER)", str(sorted(cr_roles("Stock Projected Qty"))))

		# R3 ma trận
		expect = {mgr["A"]: set(MGR_REPORTS), sysmgr: set(ADMIN_REPORTS), cashier: set(), kitchen: set()}
		label = {mgr["A"]: "Manager", sysmgr: "System Manager", cashier: "Cashier", kitchen: "Kitchen"}
		for u, allowed in expect.items():
			for rep in ADMIN_REPORTS:
				want = rep in allowed
				got = can_open(u, rep)
				ok(got == want, f"R3 {label[u]} {'mở được' if want else 'KHÔNG mở được'} {rep}", f"thực tế {got}")
		ok(not can_open(mgr["A"], OUTSIDE), f"R3 Manager KHÔNG mở được {OUTSIDE}")

		# R4 phạm vi chi nhánh
		D = {"company": company, "from_date": add_days(nowdate(), -1), "to_date": nowdate()}
		F = {
			"POS Register": {**D, "group_by": "POS Profile"},
			"Stock Ledger": {**D, "valuation_field_type": "Currency", "item_code": [stock_item]},  # 16.61: item_code là list
			WRAP: {"company": company, "item_code": stock_item},
			"General Ledger": {**D, "group_by": "Group by Voucher (Consolidated)", "categorize_by": "Categorize by Voucher (Consolidated)"},
			"Gross Profit": {**D, "group_by": "Invoice"},
		}

		def marks(k):
			b = br[k]
			return {"POS Register": b["profile"], "Stock Ledger": b["wh"], WRAP: b["wh"],
				"General Ledger": b["acc"], "Gross Profit": b["si"]}

		for me, other in (("A", "B"), ("B", "A")):
			u = mgr[me]
			for rep, flt_ in F.items():
				try:
					vals = values_in(run_rows(u, rep, flt_))
					ok(marks(me)[rep] in vals and marks(other)[rep] not in vals,
						f"R4 Manager {me}: {rep} có dữ liệu {me}, không có dữ liệu {other}",
						f"có {me}: {marks(me)[rep] in vals}, có {other}: {marks(other)[rep] in vals}")
				except Exception as e:  # noqa: BLE001
					ok(False, f"R4 Manager {me}: chạy {rep}", f"{type(e).__name__}: {str(e)[:160]}")
			# cố lọc sang chi nhánh kia
			o = br[other]
			cross = {
				"POS Register": {**D, "group_by": "Cashier", "pos_profile": o["profile"]},
				"Stock Ledger": {**F["Stock Ledger"], "warehouse": o["wh"]},
				"General Ledger": {**F["General Ledger"], "account": [o["acc"]]},
				"Gross Profit": {**F["Gross Profit"], "cost_center": [o["cc"]]},
			}
			for rep, flt_ in cross.items():
				try:
					vals = values_in(run_rows(u, rep, flt_))
					leak = marks(other)[rep] in vals or (rep == "POS Register" and o["pos_invoice"] in vals)
					ok(not leak, f"R4 Manager {me} cố lọc sang {other}: {rep} không lộ dữ liệu {other}")
				except frappe.PermissionError:
					frappe.clear_last_message()
					ok(True, f"R4 Manager {me} cố lọc sang {other}: {rep} bị chặn (PermissionError)")
				except Exception as e:  # noqa: BLE001
					ok(False, f"R4 Manager {me} cố lọc sang {other}: {rep}", f"{type(e).__name__}: {str(e)[:160]}")
			try:
				run_rows(u, WRAP, {**F[WRAP], "warehouse": o["wh"]})
				ok(False, f"R4 Manager {me} cố lọc sang {other}: {WRAP} phải bị chặn")
			except frappe.PermissionError:
				frappe.clear_last_message()
				ok(True, f"R4 Manager {me} cố lọc sang {other}: {WRAP} bị chặn")

			def lists():
				return {
					"GL Entry": {g.account for g in frappe.get_list("GL Entry", fields=["account"], filters={"voucher_no": ["in", made["si"]]})},
					"Sales Invoice": set(frappe.get_list("Sales Invoice", filters={"name": ["in", made["si"]]}, pluck="name")),
					"Stock Ledger Entry": {x.warehouse for x in frappe.get_list("Stock Ledger Entry", fields=["warehouse"], filters={"item_code": stock_item})},
					"Bin": {x.warehouse for x in frappe.get_list("Bin", fields=["warehouse"], filters={"item_code": stock_item})},
				}

			got = as_user(u, lists)
			lm = {"GL Entry": "acc", "Sales Invoice": "si", "Stock Ledger Entry": "wh", "Bin": "wh"}
			for dt, key in lm.items():
				ok(br[me][key] in got[dt] and br[other][key] not in got[dt],
					f"R4 Manager {me}: danh sách {dt} có {me}, không có {other}", str(sorted(got[dt])))

		for rep, flt_ in {**F, "Stock Projected Qty": {"company": company, "item_code": stock_item}}.items():
			try:
				vals = values_in(run_rows(sysmgr, rep, flt_))
				m = {**marks("A"), "Stock Projected Qty": br["A"]["wh"]}
				mb = {**marks("B"), "Stock Projected Qty": br["B"]["wh"]}
				ok(m[rep] in vals and mb[rep] in vals, f"R4 System Manager: {rep} thấy cả A và B")
			except Exception as e:  # noqa: BLE001
				ok(False, f"R4 System Manager: chạy {rep}", f"{type(e).__name__}: {str(e)[:160]}")

		# R6 report bọc = report chuẩn
		import re

		def js_filters(path):
			return re.findall(r'fieldname:\s*"(\w+)"', open(path, encoding="utf-8").read().split("onload")[0])

		std_js = frappe.get_app_path("erpnext", "stock", "report", "stock_projected_qty", "stock_projected_qty.js")
		wrap_js = frappe.get_app_path("mypos", "mypos", "report", "branch_stock_projected_qty", "branch_stock_projected_qty.js")
		ok(js_filters(std_js) == js_filters(wrap_js), "R6 bộ lọc bản bọc trùng report chuẩn",
			f"chuẩn {js_filters(std_js)} / bọc {js_filters(wrap_js)}")

		def norm(rows):
			return sorted(tuple(sorted((k, str(v)) for k, v in r.items())) for r in rows if r.get("item_code"))

		def total(rows):
			return round(sum(flt(r.get("projected_qty")) for r in rows if r.get("item_code")), 6)

		base = {"company": company, "item_code": stock_item}
		for k in ("A", "B"):
			std_rows = run_rows(sysmgr, "Stock Projected Qty", {**base, "warehouse": br[k]["wh"]})
			wrap_rows = run_rows(sysmgr, WRAP, {**base, "warehouse": br[k]["wh"]})
			ok(std_rows and norm(std_rows) == norm(wrap_rows) and total(std_rows) == total(wrap_rows),
				f"R6 System Manager kho {k}: bọc = chuẩn ({len(std_rows)} dòng, tổng {total(std_rows)})",
				f"chuẩn {len(std_rows)} / bọc {len(wrap_rows)}")
			mgr_rows = run_rows(mgr[k], WRAP, base)  # Manager 1 kho, không chọn kho -> tự áp kho của mình
			ok(norm(mgr_rows) == norm(std_rows) and total(mgr_rows) == total(std_rows),
				f"R6 Manager {k} (1 kho, không chọn kho): bọc = chuẩn lọc kho {k}", f"bọc {len(mgr_rows)} / chuẩn {len(std_rows)}")
		all_std = run_rows(sysmgr, "Stock Projected Qty", base)
		all_wrap = run_rows(sysmgr, WRAP, base)
		ok(norm(all_std) == norm(all_wrap) and total(all_std) == total(all_wrap),
			f"R6 System Manager không chọn kho: bọc = chuẩn ({len(all_std)} dòng)")
		nowh = mkuser("mgrnowh", ["POS MANAGER"])
		frappe.db.commit()
		frappe.clear_cache(user=nowh)
		ok(len([r for r in run_rows(nowh, WRAP, base) if r.get("item_code")]) == 0,
			"R6 Manager không có User Permission kho: 0 dòng")

		# R5 cảnh báo
		blank = frappe.db.sql("""SELECT COUNT(*) FROM `tabSales Invoice` WHERE docstatus = 1
			AND (IFNULL(cost_center, '') = '' OR IFNULL(pos_profile, '') = '')""")[0][0]
		if blank:
			print(f"WARN R5 {blank} Sales Invoice đã submit có cost_center hoặc pos_profile trống: Manager mọi chi nhánh thấy được trong "
				"Gross Profit / danh sách Sales Invoice (Strict User Permissions = 0, docs/rules/reports.md)")
		else:
			print("INFO R5 không có Sales Invoice nào trống cost_center / pos_profile")
		real = frappe.db.sql("""SELECT DISTINCT hr.parent FROM `tabHas Role` hr JOIN `tabUser` u ON u.name = hr.parent
			WHERE hr.parenttype = 'User' AND hr.role = 'POS MANAGER' AND u.enabled = 1 AND u.name NOT LIKE %s""", (f"{PREFIX}%",), pluck=True)
		for u in real:
			if "System Manager" in frappe.get_roles(u):
				continue
			have = {(x.allow, x.applicable_for or "*") for x in frappe.get_all("User Permission", filters={"user": u},
				fields=["allow", "applicable_for"])}
			need = [("POS Profile", "*"), ("Warehouse", "Bin"), ("Warehouse", "Stock Ledger Entry"), ("Account", "GL Entry"),
				("Cost Center", "GL Entry"), ("Cost Center", "Sales Invoice")]
			missing = [f"{a} -> {d}" for a, d in need if (a, d) not in have]
			if missing:
				print(f"WARN R5 Manager thật {u} thiếu User Permission: {missing} (thấy dữ liệu mọi chi nhánh ở report tương ứng)")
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
				d.cancel()
			for ledger in ("GL Entry", "Payment Ledger Entry", "Stock Ledger Entry"):
				frappe.db.delete(ledger, {"voucher_type": dt, "voucher_no": name})
			for rv in frappe.get_all("Repost Item Valuation", filters={"voucher_no": name}, pluck="name"):
				frappe.delete_doc("Repost Item Valuation", rv, force=1, ignore_permissions=True)
			frappe.delete_doc(dt, name, force=1, ignore_permissions=True)

		for dt, key in (("Sales Invoice", "si"), ("Stock Reconciliation", "sr")):
			for n in made[key]:
				try:
					retry(drop_voucher, dt, n)
				except Exception as e:  # noqa: BLE001
					frappe.db.rollback()
					print(f"WARN chưa dọn được {dt} {n}: {str(e)[:120]}")
		# món tồn kho tạm (thuộc Item Group của quán A) + kho / TK / Cost Center tạm: dọn TRƯỚC quán thử
		try:
			for code in made["items"]:
				frappe.db.delete("Stock Ledger Entry", {"item_code": code})
				frappe.db.delete("Bin", {"item_code": code})
			frappe.db.commit()
		except Exception:  # noqa: BLE001
			frappe.db.rollback()
		for dt, key in (("Item", "items"), ("Warehouse", "wh"), ("Account", "acc"), ("Cost Center", "cc")):
			for n in made[key]:
				if frappe.db.exists(dt, n):
					try:
						retry(frappe.delete_doc, dt, n, force=1, ignore_permissions=True)
					except Exception as e:  # noqa: BLE001
						frappe.db.rollback()
						print(f"WARN chưa xóa được {dt} {n} (xóa tay): {str(e)[:120]}")
		for s in shops:  # hóa đơn POS, ca, profile, branch, món, giá... của quán thử
			try:
				zz_test_shop("drop", s["tag"])
			except Exception as ex:  # noqa: BLE001
				print(f"WARN dọn quán thử {s['tag']}: {str(ex)[:120]}")
		# user tạm SAU quán thử (ca của quán B mang user thu ngân tạm)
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
