def check_report_access():
	"""Card "Reports" + quyền mở report theo role (mypos 0.4.0, docs/rules/reports.md). Ghi USER TẠM rồi dọn.

	    bench --site <site> execute mypos.selfcheck.report_access_check.check_report_access

	Chạy SAU migrate (after_migrate tạo Custom Role + quyền PERMS). User tạm (System User, không commit; lỡ commit ngầm thì xóa):
	  Manager = CHỈ POS MANAGER (không role ERPNext), Cashier, Kitchen, System Manager (chỉ role này).
	R1 workspace: MYPOS Manager có card Reports = POS Register, Stock Ledger, Stock Projected Qty; MYPOS Admin = 5 report;
	   MYPOS Cashier / Kitchen không có link Report nào.
	R2 Custom Role của từng report có role mypos đúng; POS MANAGER KHÔNG có ở General Ledger / Gross Profit.
	R3 ma trận mở report (`query_report.get_report_doc` = cùng kiểm tra với URL /app/query-report/<tên>):
	   Manager 3 có / 2 không, System Manager 5 có, Cashier / Kitchen 0; Manager bị chặn ở report ngoài danh sách (Trial Balance).
	   Report được mở thì chạy thật (`query_report.run`, bộ lọc tối thiểu) không lỗi.
	R4 Manager thấy card Reports ở workspace MYPOS Manager (đã lọc quyền) đủ 3 link.
	R5 phạm vi chi nhánh (cần >= 2 POS Profile đang bật có Branch + kho khác nhau, không đủ -> SKIP): Manager có User Permission
	   Branch + POS Profile (mọi DocType) + Warehouse (chỉ Stock Ledger Entry) của chi nhánh A -> POS Register chỉ profile A,
	   Stock Ledger chỉ kho A. Stock Projected Qty KHÔNG lọc chi nhánh (đã biết, chỉ in INFO).
	"""
	import json
	import time
	from collections import defaultdict

	import frappe
	from frappe.utils import add_days, nowdate

	from mypos.setup.report_access import REPORT_ROLES

	MANAGER_REPORTS = ["POS Register", "Stock Ledger", "Stock Projected Qty"]
	ADMIN_REPORTS = MANAGER_REPORTS + ["General Ledger", "Gross Profit"]
	OUTSIDE = "Trial Balance"
	PREFIX = "zz.test.rep"
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	results, made = [], []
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

	def mkuser(label, roles):
		email = f"{PREFIX}.{label}.{frappe.generate_hash(length=5).lower()}@example.com"
		u = frappe.get_doc({"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
			"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles]})
		u.flags.no_welcome_mail = True
		u.insert(ignore_permissions=True)
		made.append(email)
		return email

	def can_open(user, report):
		from frappe.desk.query_report import get_report_doc

		frappe.set_user(user)
		crc()
		try:
			get_report_doc(report)
			return True
		except frappe.PermissionError:
			frappe.clear_last_message()
			return False
		finally:
			frappe.set_user("Administrator")
			crc()

	company = frappe.defaults.get_global_default("company") or (frappe.get_all("Company", pluck="name") or [None])[0]
	FILTERS = {
		"POS Register": {"company": company, "from_date": add_days(nowdate(), -30), "to_date": nowdate(), "group_by": "POS Profile"},
		"Stock Ledger": {"company": company, "from_date": add_days(nowdate(), -30), "to_date": nowdate(), "valuation_field_type": "Currency"},
		"Stock Projected Qty": {"company": company},
		"General Ledger": {"company": company, "from_date": add_days(nowdate(), -30), "to_date": nowdate(),
			"group_by": "Group by Voucher (Consolidated)", "categorize_by": "Categorize by Voucher (Consolidated)"},
		"Gross Profit": {"company": company, "from_date": add_days(nowdate(), -30), "to_date": nowdate(), "group_by": "Invoice"},
	}

	def run_rows(user, report, extra=None):
		from frappe.desk.query_report import run

		frappe.set_user(user)
		crc()
		try:
			res = run(report, filters={**FILTERS[report], **(extra or {})}, ignore_prepared_report=True)
			return [r for r in (res.get("result") or []) if isinstance(r, dict)]
		finally:
			frappe.set_user("Administrator")
			crc()

	try:
		frappe.set_user("Administrator")
		# R1 workspace (file đã nạp vào DB khi migrate)
		def report_links(ws):
			if not frappe.db.exists("Workspace", ws):
				return None
			return [l.link_to for l in frappe.get_doc("Workspace", ws).links if l.type == "Link" and l.link_type == "Report"]

		ok(report_links("MYPOS Manager") == MANAGER_REPORTS, "R1 MYPOS Manager: card Reports = 3 report", str(report_links("MYPOS Manager")))
		ok(report_links("MYPOS Admin") == ADMIN_REPORTS, "R1 MYPOS Admin: card Reports = 5 report", str(report_links("MYPOS Admin")))
		for ws in ("MYPOS Cashier", "MYPOS Kitchen"):
			ok(report_links(ws) == [], f"R1 {ws}: không có link Report", str(report_links(ws)))

		# R2 Custom Role
		for report, wanted in REPORT_ROLES.items():
			name = frappe.db.get_value("Custom Role", {"report": report}, "name")
			roles = {r.role for r in frappe.get_doc("Custom Role", name).roles} if name else set()
			ok(name and set(wanted) <= roles, f"R2 Custom Role {report} có {list(wanted)}", str(sorted(roles)))
			if report not in MANAGER_REPORTS:
				ok("POS MANAGER" not in roles, f"R2 {report}: không có POS MANAGER", str(sorted(roles)))

		# R3 ma trận
		users = {
			"Manager": mkuser("manager", ["POS MANAGER"]),
			"Cashier": mkuser("cashier", ["POS CASHIER"]),
			"Kitchen": mkuser("kitchen", ["POS KITCHEN"]),
			"System Manager": mkuser("sysmgr", ["System Manager"]),
		}
		expect = {"Manager": set(MANAGER_REPORTS), "System Manager": set(ADMIN_REPORTS), "Cashier": set(), "Kitchen": set()}
		for label, user in users.items():
			for report in ADMIN_REPORTS:
				want = report in expect[label]
				got = can_open(user, report)
				ok(got == want, f"R3 {label} {'mở được' if want else 'KHÔNG mở được'} {report}", f"thực tế {got}")
				if got and want:
					try:
						run_rows(user, report)
						ok(True, f"R3 {label} chạy {report}")
					except Exception as e:  # noqa: BLE001
						ok(False, f"R3 {label} chạy {report}", f"{type(e).__name__}: {str(e)[:150]}")
		ok(not can_open(users["Manager"], OUTSIDE), f"R3 Manager KHÔNG mở được {OUTSIDE} (ngoài danh sách)")

		# R4 Manager thấy card Reports trong workspace (đã lọc quyền)
		from frappe.desk.desktop import get_desktop_page

		frappe.set_user(users["Manager"])
		crc()
		try:
			page = get_desktop_page(json.dumps({"name": "MYPOS Manager", "title": "MYPOS Manager", "public": 1}))
			cards = {c.get("label"): [l.get("link_to") for l in c.get("links", [])] for c in page.get("cards", {}).get("items", [])}
		except Exception as e:  # noqa: BLE001
			cards = {"ERR": str(e)[:150]}
		finally:
			frappe.set_user("Administrator")
			crc()
		ok(cards.get("Reports") == MANAGER_REPORTS, "R4 Manager thấy card Reports đủ 3 link", str(cards.get("Reports", cards)))

		# R5 phạm vi chi nhánh
		profiles = frappe.get_all("POS Profile", filters={"disabled": 0, "branch": ["is", "set"]},
			fields=["name", "branch", "warehouse"], order_by="name asc")
		pa = next((p for p in profiles if p.warehouse and not p.name.startswith("ZZTEST")), None)
		others = [p for p in profiles if pa and p.warehouse and p.warehouse != pa.warehouse]
		if not pa or not others:
			print("SKIP R5: cần >= 2 POS Profile đang bật có Branch + kho khác nhau")
		else:
			mgr_a = mkuser("mgr-a", ["POS MANAGER"])
			for allow, val, app in (("Branch", pa.branch, None), ("POS Profile", pa.name, None),
					("Warehouse", pa.warehouse, "Stock Ledger Entry")):
				frappe.get_doc({"doctype": "User Permission", "user": mgr_a, "allow": allow, "for_value": val,
					"apply_to_all_doctypes": 0 if app else 1, "applicable_for": app}).insert(ignore_permissions=True)
			frappe.clear_cache(user=mgr_a)
			rows = run_rows(mgr_a, "POS Register")
			seen = sorted({r.get("pos_profile") for r in rows if r.get("pos_profile")})
			ok(set(seen) <= {pa.name}, f"R5 POS Register (Manager {pa.branch}) chỉ profile {pa.name} ({len(rows)} dòng)", str(seen))
			rows = run_rows(mgr_a, "Stock Ledger")
			seen = sorted({r.get("warehouse") for r in rows if r.get("warehouse")})
			ok(set(seen) <= {pa.warehouse}, f"R5 Stock Ledger (Manager {pa.branch}) chỉ kho {pa.warehouse} ({len(rows)} dòng)", str(seen))
			rows = run_rows(mgr_a, "Stock Projected Qty")
			seen = sorted({r.get("warehouse") for r in rows if r.get("warehouse")})
			print(f"INFO R5 Stock Projected Qty KHÔNG lọc chi nhánh (đã biết, docs/rules/reports.md): Manager {pa.branch} thấy kho {seen}")
			rows = run_rows(users["System Manager"], "Stock Ledger")
			print(f"INFO R5 System Manager: Stock Ledger thấy kho {sorted({r.get('warehouse') for r in rows if r.get('warehouse')})}")
	except Exception:
		ok(False, "Lỗi ngoài dự kiến")
		import traceback

		traceback.print_exc()
	finally:
		frappe.set_user(original_user if original_user != "Guest" else "Administrator")
		frappe.db.rollback()
		for e in made:
			frappe.clear_cache(user=e)
		for e in [u for u in made if frappe.db.exists("User", u)]:
			try:
				for up in frappe.get_all("User Permission", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "User Permission", up, force=1, ignore_permissions=True)
				for c in frappe.get_all("Contact", filters={"user": e}, pluck="name"):
					retry(frappe.delete_doc, "Contact", c, force=1, ignore_permissions=True)
				retry(frappe.delete_doc, "User", e, force=1, ignore_permissions=True)
				print(f"WARN có commit ngầm, đã xóa user tạm {e}")
			except Exception as ex:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN chưa xóa được {e} (xóa tay, lọc '{PREFIX}'): {str(ex)[:100]}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
