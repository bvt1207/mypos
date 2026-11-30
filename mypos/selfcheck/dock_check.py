def check_dock():
	"""Dock "mypos" (rail trái của Desk, Frappe 16.61) + lọc theo role. Ghi USER TẠM rồi dọn (không cần dữ liệu quán).

	    bench --site <site> execute mypos.selfcheck.dock_check.check_dock

	Chạy SAU migrate (+ clear-cache). Cơ chế (đã đọc mã Frappe 16.61, docs/rules/workspace.md §2):
	- File `mypos/dock/mypos/mypos.json` (gốc package) được `sync_for` nạp khi migrate / install-app (APP_ROOTED_DOCTYPES).
	- Dock có MỘT dòng `link_type = Sidebar`, `link_to = MYPOS`. Dòng Sidebar chỉ lọc theo "module bị chặn" (`dock.is_reachable`),
	  không lọc role; cả dock của app bị bỏ khi `has_app_permission()` = False (`boot.get_app_data`).
	- Lọc theo role nằm ở mục Workspace của Sidebar "MYPOS" (`Workspace.roles` -> `allowed_workspaces`, `desk/utils.is_item_allowed`).
	Kiểm:
	1) file + record Dock khớp nhau (standard 1, user trống, không mount_on, đúng 1 dòng Sidebar MYPOS có icon + title);
	   không còn Desktop Icon nào của app mypos (Frappe tự dọn bản standard mồ côi khi migrate).
	2) từng user tạm (POS CASHIER / POS KITCHEN / POS MANAGER / System Manager / không role POS) + Administrator:
	   `get_app_entry_set` + `app_data.dock` (rail có / không có MYPOS), mục Workspace của Sidebar MYPOS sau lọc quyền
	   (Cashier chỉ Cashier, Kitchen chỉ Kitchen, Manager chỉ Manager, System Manager / Administrator đủ 4),
	   và điểm đến khi bấm nút rail = mục đầu tiên của Sidebar đã lọc.
	Không commit user tạm; cuối hàm rollback, user lỡ bị commit ngầm thì xóa (giống apps_screen_roles_check).
	"""
	import json
	import os
	import time

	import frappe

	APP = "mypos"
	DOCK = "mypos"
	SIDEBAR = "MYPOS"
	PREFIX = "zz.test.dock"
	ALL_WS = ["MYPOS Admin", "MYPOS Manager", "MYPOS Cashier", "MYPOS Kitchen"]
	# (nhãn, roles, thấy rail MYPOS?, workspace thấy trong Sidebar theo thứ tự)
	CASES = [
		("POS CASHIER", ["POS CASHIER"], True, ["MYPOS Cashier"]),
		("POS KITCHEN", ["POS KITCHEN"], True, ["MYPOS Kitchen"]),
		("POS MANAGER", ["POS MANAGER"], True, ["MYPOS Manager"]),
		("System Manager", ["System Manager"], True, ALL_WS),
		("không role POS", [], False, []),
	]
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())

	results = []
	original_user = frappe.session.user
	made = []

	def ok(cond, label, detail=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {label}" + (f" — {detail}" if detail and not cond else ""))

	def clear_request_cache():
		cache = getattr(frappe.local, "request_cache", None)
		if cache is not None and hasattr(cache, "clear"):
			cache.clear()

	def retry_deadlock(fn, *args, **kwargs):
		for attempt in range(3):
			try:
				result = fn(*args, **kwargs)
				frappe.db.commit()
				return result
			except DEADLOCK:
				frappe.db.rollback()
				if attempt == 2:
					raise
				time.sleep(1)

	def row_of(item):
		return {k: (item.get(k) or "") for k in ("link_type", "link_to", "url", "icon", "title")}

	def sidebar_workspaces(user):
		from frappe.desk.doctype.sidebar.sidebar import get_module_landing_route, resolve_sidebar

		resolved = resolve_sidebar(SIDEBAR, user)
		items = (resolved.as_boot_entry().get("items") or []) if resolved else []
		names = [i.get("link_to") for i in items if i.get("type") == "Link" and i.get("link_type") == "Workspace"]
		return names, get_module_landing_route(items), items

	def probe(label, user, expect_rail, expect_ws):
		from frappe.boot import get_app_data
		from frappe.desk.doctype.dock.dock import get_app_entry_set

		print(f"== {label}: {user}")
		frappe.set_user(user)
		clear_request_cache()
		try:
			entry = next((a for a in get_app_data() if a.get("app_name") == APP), None)
			rail = [(e.get("link_type"), e.get("link_to")) for e in ((entry or {}).get("dock") or [])]
			want_rail = [("Sidebar", SIDEBAR)] if expect_rail else []
			ok(rail == want_rail, f"{label}: rail MYPOS = {want_rail}", f"thực tế {rail}")
			if expect_rail:
				entries = [(e.get("link_type"), e.get("link_to")) for e in get_app_entry_set(APP)]
				ok(entries == want_rail, f"{label}: get_app_entry_set(mypos) = {want_rail}", f"thực tế {entries}")
			names, landing, items = sidebar_workspaces(user)
			ok(names == expect_ws, f"{label}: Sidebar MYPOS chỉ có {expect_ws}", f"thực tế {names}")
			others = [i.get("link_to") for i in items if i.get("type") == "Link" and i.get("link_type") != "Workspace"]
			ok(not others, f"{label}: Sidebar MYPOS không có mục DocType / URL", f"thực tế {others}")
			if expect_ws:
				want = "/desk/" + frappe.utils.slug(expect_ws[0])
				ok(landing == want, f"{label}: bấm nút rail MYPOS -> {want}", f"thực tế {landing}")
		finally:
			frappe.set_user(original_user)
			clear_request_cache()

	try:
		frappe.set_user("Administrator")
		# 1) file + record
		path = frappe.get_app_path(APP, "dock", DOCK, f"{DOCK}.json")
		ok(os.path.isfile(path), f"file Dock có thật: {path}")
		file_doc = json.load(open(path, encoding="utf-8")) if os.path.isfile(path) else {}
		file_rows = [row_of(r) for r in file_doc.get("items") or []]
		ok(file_rows == [{"link_type": "Sidebar", "link_to": SIDEBAR, "url": "", "icon": file_rows[0]["icon"] if file_rows else "",
			"title": "MYPOS"}] and bool(file_rows and file_rows[0]["icon"]),
			"file: đúng 1 dòng Sidebar MYPOS, có icon + title", f"{file_rows}")
		if not frappe.db.exists("Dock", DOCK):
			ok(False, f"record Dock '{DOCK}' tồn tại (chưa migrate?)")
		else:
			doc = frappe.get_doc("Dock", DOCK)
			ok(doc.app == APP and int(doc.standard) == 1 and not doc.user and not doc.mount_on,
				"record: app = mypos, standard = 1, user trống, không mount_on",
				f"app={doc.app!r} standard={doc.standard!r} user={doc.user!r} mount_on={doc.mount_on!r}")
			db_rows = [row_of(r) for r in doc.items]
			ok(db_rows == file_rows, "record: các dòng khớp file", f"DB {db_rows}")
		layers = frappe.get_all("Dock", filters={"app": APP, "standard": 0}, fields=["name", "user"])
		if layers:
			print(f"INFO site / user đã tự xếp dock mypos (không phải lỗi, chỉ đè thứ tự / ẩn hiện): {layers}")
		ok(frappe.db.exists("Sidebar", SIDEBAR), f"Sidebar '{SIDEBAR}' tồn tại")
		icons = frappe.get_all("Desktop Icon", filters={"app": APP}, pluck="name")
		ok(not icons, "không còn Desktop Icon nào của app mypos", f"{icons}")

		# 2) theo role
		tag = frappe.generate_hash(length=6).lower()
		for i, (label, roles, _rail, _ws) in enumerate(CASES, 1):
			email = f"{PREFIX}.{tag}.{i}@example.com"
			user = frappe.get_doc({
				"doctype": "User", "email": email, "first_name": f"ZZTEST {label}", "send_welcome_email": 0,
				"enabled": 1, "user_type": "System User", "roles": [{"role": r} for r in roles],
			})
			user.flags.no_welcome_mail = True
			user.insert(ignore_permissions=True)
			made.append(email)
		for i, (label, _roles, expect_rail, expect_ws) in enumerate(CASES):
			probe(label, made[i], expect_rail, expect_ws)
		probe("Administrator", "Administrator", True, ALL_WS)
	except Exception as e:  # noqa: BLE001
		ok(False, "Lỗi ngoài dự kiến", repr(e)[:200])
		import traceback

		traceback.print_exc()
	finally:
		frappe.set_user(original_user)
		frappe.db.rollback()
		for email in made:
			frappe.clear_cache(user=email)
		left = [u for u in made if frappe.db.exists("User", u)]
		failed = []
		for u in left:
			try:
				for c in frappe.get_all("Contact", filters={"user": u}, pluck="name"):
					retry_deadlock(frappe.delete_doc, "Contact", c, force=1, ignore_permissions=True)
				retry_deadlock(frappe.delete_doc, "User", u, force=1, ignore_permissions=True)
			except Exception as e:  # noqa: BLE001
				frappe.db.rollback()
				failed.append(f"{u}: {str(e)[:100]}")
		if left:
			print(f"WARN có commit ngầm, đã xóa user tạm: {[u for u in left if not frappe.db.exists('User', u)]}")
		if failed:
			print(f"WARN chưa xóa được (xóa tay trên Desk → User, lọc '{PREFIX}'): {failed}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
