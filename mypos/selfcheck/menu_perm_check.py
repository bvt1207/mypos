def check_menu_perms():
	"""Chỉ đọc: MYPOS Menu / MYPOS Menu Item không còn quyền của role thừa (PERMS_DROP_ROLES, 2026-12-06), 3 role POS vẫn đủ quyền.

	bench --site <site> execute mypos.selfcheck.menu_perm_check.check_menu_perms
	Chạy SAU `bench migrate` (after_migrate xóa dòng Custom DocPerm thừa, sync DocType xóa DocPerm chuẩn khỏi JSON).
	"""
	import json

	import frappe

	from mypos.setup.roles import PERMS, PERMS_DROP_ROLES

	results = []

	def ok(case, cond, extra=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {case} {extra}")

	# M1: file JSON không còn role thừa
	for dt in ("MYPOS Menu", "MYPOS Menu Item"):
		path = frappe.get_module_path("MYPOS", "doctype", frappe.scrub(dt), frappe.scrub(dt) + ".json")
		with open(path, encoding="utf-8") as f:
			roles = [p.get("role") for p in json.load(f).get("permissions", [])]
		ok(f"M1 {dt}: JSON chỉ còn System Manager", roles == ["System Manager"], roles)

	# M2: DocPerm chuẩn trên site (sau sync) + M3: Custom DocPerm không còn role thừa
	for dt, drop in PERMS_DROP_ROLES.items():
		std = frappe.get_all("DocPerm", filters={"parent": dt, "role": ["in", drop]}, pluck="role")
		ok(f"M2 {dt}: DocPerm chuẩn không còn {drop}", not std, std)
		cus = frappe.get_all("Custom DocPerm", filters={"parent": dt, "role": ["in", drop]}, pluck="role")
		ok(f"M3 {dt}: Custom DocPerm không còn {drop}", not cus, cus)
	item_std = frappe.get_all("DocPerm", filters={"parent": "MYPOS Menu Item", "role": ["in", ["Manager", "Sales User"]]}, pluck="role")
	ok("M2 MYPOS Menu Item: DocPerm chuẩn không còn Manager / Sales User", not item_std, item_std)

	# M4: role POS + System Manager vẫn đủ quyền trên MYPOS Menu như PERMS / JSON
	for role, doctypes in PERMS.items():
		ptypes = doctypes.get("MYPOS Menu")
		if not ptypes:
			continue
		row = frappe.db.get_value("Custom DocPerm", {"parent": "MYPOS Menu", "role": role, "permlevel": 0}, ptypes, as_dict=True)
		ok(f"M4 MYPOS Menu / {role}: đủ {ptypes}", row and all(row.get(p) for p in ptypes), row)
	sm = frappe.db.get_value("Custom DocPerm", {"parent": "MYPOS Menu", "role": "System Manager", "permlevel": 0},
		["read", "write", "create", "delete"], as_dict=True)
	ok("M4 MYPOS Menu / System Manager: R W C D", sm and all(sm.values()), sm)

	failed = [r for r in results if not r]
	print("== KẾT QUẢ:", "PASS" if not failed else f"FAIL ({len(failed)})", f"— {len(results) - len(failed)}/{len(results)} ==")
	return not failed
