def check_gift_names():
	"""Dòng HÀNG TẶNG (Pricing Rule tặng hàng) hiện tên món, không hiện mã — món thường + món có size.

	    bench --site <site> execute mypos.selfcheck.gift_name_check.check_gift_names

	Quán thử ZZTEST-* (test_shop) + dữ liệu tạm dọn trong finally:
	- món thường: <tag>-FREE, luật "mua 2 tặng 1" (same_item) đặt trên mã món;
	- món có size: món gốc <tag>-GV (has_variants, thuộc tính "Size") + 2 biến thể tạo bằng ERPNext `create_variant`, giá trên Price List
	  quán thử, món gốc thêm vào MYPOS Menu; luật "mua 2 tặng 1" (same_item) đặt trên MÓN GỐC (áp cho mọi size). Site chưa có
	  Item Attribute "Size" -> tạo tạm (S / M / L) rồi xóa;
	- user tạm POS KITCHEN (Applicable for Users, default) để đọc màn Pha chế; Customer + MYPOS Order QR tạm cho preview /order.
	Kiểm, cho từng trường hợp:
	  G1 preview /pos: dòng tặng có item_name = tên món (biến thể: "<tên món gốc> · <size>"), khác item_code; giá 0.
	  G2 biến thể: hàng tặng là ĐÚNG biến thể đã mua (mua M tặng M) -> trừ tồn / định mức của biến thể đó (logic ERPNext, không đổi).
	  G3 preview /order (customer_order_api.preview): cùng tên.
	  G4 màn khách (preview display=1 -> giỏ; _lines của đơn nháp): cùng tên, size rỗng (size nằm trong tên).
	  G5 đơn nháp: POS Invoice Item dòng tặng có item_name = Item.item_name (do ERPNext ghi), item_code = biến thể đã mua.
	  G6 get_order_detail: dòng tặng is_free_item = 1, item_name như G1, size rỗng.
	  G7 get_kitchen_orders (POS KITCHEN, tab Chưa làm, sau thu tiền mặt): dòng tặng có mặt, tên như G1 (đơn gửi bếp đúng size).
	"""
	import time
	import traceback

	import frappe
	from frappe.utils import cint, flt

	from mypos.mypos.api import customer_display_api as CD
	from mypos.mypos.api import customer_order_api as C
	from mypos.mypos.api import pos_api as P
	from mypos.selfcheck.test_shop import zz_test_shop

	KITCHEN_USER = "zz.test.gift.k@example.com"
	DEADLOCK = getattr(frappe, "QueryDeadlockError", None) or getattr(frappe.exceptions, "QueryDeadlockError", ())
	results = []
	made_inv = []
	made_attr = {"name": None}

	def ok(case, cond, extra=""):
		results.append(bool(cond))
		print(f"{'PASS' if cond else 'FAIL'} {case}" + (f" — {extra}" if extra and not cond else ""))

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

	def drop_user():
		try:
			frappe.db.rollback()
			for c in frappe.get_all("Contact", filters={"email_id": KITCHEN_USER}, pluck="name"):
				retry(frappe.delete_doc, "Contact", c, force=1, ignore_permissions=True)
			if frappe.db.exists("User", KITCHEN_USER):
				retry(frappe.delete_doc, "User", KITCHEN_USER, force=1, ignore_permissions=True)
		except Exception as e:  # noqa: BLE001
			frappe.db.rollback()
			print(f"WARN không xóa được user tạm {KITCHEN_USER}: {str(e)[:120]}")

	frappe.set_user("Administrator")
	drop_user()
	shop = zz_test_shop("create")
	if not shop.get("ok"):
		print(f"SKIP: {shop.get('reason')}")
		print("KẾT QUẢ: SKIP")
		return None
	t = shop["tag"]
	try:
		company = shop["company"]
		currency = frappe.db.get_value("Price List", shop["price_list"], "currency")

		# --- món có size: thuộc tính "Size" (có sẵn hoặc tạm), món gốc + 2 biến thể ---
		attr = P.SIZE_ATTRIBUTE
		if not frappe.db.exists("Item Attribute", attr):
			frappe.get_doc({"doctype": "Item Attribute", "attribute_name": attr, "item_attribute_values": [
				{"attribute_value": "Small", "abbr": "S"}, {"attribute_value": "Medium", "abbr": "M"},
				{"attribute_value": "Large", "abbr": "L"}]}).insert(ignore_permissions=True)
			made_attr["name"] = attr
		values = frappe.get_all("Item Attribute Value", filters={"parent": attr},
			fields=["attribute_value", "abbr"], order_by="idx asc", limit=2)
		if len(values) < 2:
			raise Exception(f"Item Attribute {attr} cần ít nhất 2 giá trị")
		tmpl_code = f"{t}-GV"
		tmpl_name = f"{t} Ly size"
		frappe.get_doc({"doctype": "Item", "item_code": tmpl_code, "item_name": tmpl_name, "item_group": shop["item_group"],
			"stock_uom": "Nos", "is_stock_item": 0, "is_sales_item": 1, "has_variants": 1, "include_item_in_manufacturing": 0,
			"attributes": [{"attribute": attr}]}).insert(ignore_permissions=True)
		from erpnext.controllers.item_variant import create_variant

		variants = []  # (code, size label)
		for v in values:
			var = create_variant(tmpl_code, {attr: v.attribute_value})
			var.insert(ignore_permissions=True)
			variants.append((var.name, v.abbr or v.attribute_value))
			frappe.get_doc({"doctype": "Item Price", "item_code": var.name, "price_list": shop["price_list"],
				"price_list_rate": 30000, "uom": "Nos", "selling": 1, "currency": currency}).insert(ignore_permissions=True)
		menu = frappe.get_doc("MYPOS Menu", shop["menu"])
		menu.append("items", {"item_code": tmpl_code})
		menu.save(ignore_permissions=True)

		# --- luật tặng: món thường (mã món) + món có size (đặt trên món gốc) ---
		for code in (shop["item_free"], tmpl_code):
			frappe.get_doc({"doctype": "Pricing Rule", "title": f"{t} Mua 2 tặng 1 {code[-4:]}", "apply_on": "Item Code",
				"items": [{"item_code": code}], "price_or_product_discount": "Product", "selling": 1, "min_qty": 2,
				"same_item": 1, "free_qty": 1, "company": company, "priority": 20, "applicable_for": ""}).insert(ignore_permissions=True)

		# --- user pha chế tạm + khách / mã QR tạm cho /order ---
		frappe.get_doc({"doctype": "User", "email": KITCHEN_USER, "first_name": "ZZTEST GIFT", "user_type": "System User",
			"send_welcome_email": 0, "enabled": 1, "roles": [{"role": "POS KITCHEN"}]}).insert(ignore_permissions=True)
		prof = frappe.get_doc("POS Profile", shop["pos_profile"])
		prof.append("applicable_for_users", {"user": KITCHEN_USER, "default": 1})
		prof.save(ignore_permissions=True)
		cust = frappe.get_doc({"doctype": "Customer", "customer_name": f"{t} Khach QR", "customer_type": "Individual",
			"customer_group": frappe.db.get_value("Customer", shop["walk_in"], "customer_group"),
			"territory": frappe.db.get_value("Customer", shop["walk_in"], "territory")}).insert(ignore_permissions=True).name
		qr = frappe.get_doc({"doctype": "MYPOS Order QR", "branch": shop["branch"], "enabled": 1}).insert(ignore_permissions=True)
		frappe.db.commit()
		token, _exp = C._issue_session(cust, qr.name, shop["branch"], "Khach QR")

		item_names = dict(frappe.get_all("Item", filters={"name": ["in", [shop["item_free"]] + [c for c, _s in variants]]},
			fields=["name", "item_name"], as_list=True))
		buy_var, buy_size = variants[1]  # mua size thứ hai (vd. M), mong đợi tặng đúng size đó
		cases = [
			("món thường", shop["item_free"], frappe.db.get_value("Item", shop["item_free"], "item_name")),
			(f"món có size ({buy_size})", buy_var, f"{tmpl_name} · {buy_size}"),
		]
		for label, code, want in cases:
			print(f"== {label}: mua 2 × {code}, mong đợi dòng tặng '{want}'")
			rows = [{"item_code": code, "qty": 2, "options": []}]

			pv = P.preview_pricing(rows, customer=shop["walk_in"], price_list=shop["price_list"], display=1)
			gifts = [i for i in pv["items"] if cint(i["is_free_item"])]
			g = gifts[0] if gifts else {}
			ok(f"G1 {label}: preview /pos có dòng tặng, tên '{want}', khác mã, giá 0",
				len(gifts) == 1 and g.get("item_name") == want and g.get("item_name") != g.get("item_code") and flt(g.get("rate")) == 0,
				str(gifts))
			ok(f"G2 {label}: tặng đúng món / biến thể đã mua ({code})", g.get("item_code") == code, str(g.get("item_code")))

			pq = C.preview(token, rows)
			qg = [i for i in pq["items"] if cint(i["is_free_item"])]
			ok(f"G3 {label}: preview /order dòng tặng tên '{want}'", len(qg) == 1 and qg[0].get("item_name") == want, str(qg))

			cart = (CD._read("Administrator").get("cart") or {}).get("lines") or []
			cg = [ln for ln in cart if cint(ln.get("is_free_item"))]
			ok(f"G4 {label}: màn khách (giỏ) dòng tặng '{want}', size rỗng",
				len(cg) == 1 and cg[0]["item_name"] == want and cg[0]["size"] == "", str(cg))

			res = P.create_draft_order(items=rows, order_type="Take Away", customer_name=shop["walk_in"],
				mode_of_payment=shop["mop_cash"], branch_name=shop["branch"], price_list=shop["price_list"])
			name = res["invoice_name"]
			made_inv.append(name)
			inv = frappe.get_doc("POS Invoice", name)
			fr = [r for r in inv.items if cint(r.is_free_item)]
			ok(f"G5 {label}: POS Invoice Item dòng tặng item_code = {code}, item_name = Item.item_name",
				len(fr) == 1 and fr[0].item_code == code and fr[0].item_name == item_names.get(code),
				str([(r.item_code, r.item_name) for r in fr]))
			dl = [ln for ln in CD._lines(inv) if cint(ln["is_free_item"])]
			ok(f"G4 {label}: màn khách (đơn) dòng tặng '{want}', size rỗng",
				len(dl) == 1 and dl[0]["item_name"] == want and dl[0]["size"] == "", str(dl))

			det = P.get_order_detail(name)
			dg = [i for i in det["items"] if cint(i.get("is_free_item"))]
			ok(f"G6 {label}: chi tiết đơn dòng tặng '{want}', size rỗng",
				len(dg) == 1 and dg[0]["item_name"] == want and dg[0]["size"] == "", str(dg))

			P.pay_cash(name)
			frappe.db.commit()
			frappe.set_user(KITCHEN_USER)
			try:
				ko = {o["name"]: o for o in P.get_kitchen_orders(status="Chưa làm")}
			finally:
				frappe.set_user("Administrator")
			kg = [i for i in (ko.get(name) or {}).get("items", []) if cint(i.get("is_free_item"))]
			ok(f"G7 {label}: màn Pha chế có đơn + dòng tặng '{want}' (biến thể {code})",
				name in ko and len(kg) == 1 and kg[0]["item_name"] == want and kg[0]["item_code"] == code, str(kg))
	except Exception:
		ok("Lỗi ngoài dự kiến", False)
		traceback.print_exc()
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		try:
			CD._write("Administrator", {"phase": "idle"})  # màn khách của Administrator về trống
		except Exception:  # noqa: BLE001
			pass
		for n in made_inv:
			if not frappe.db.exists("POS Invoice", n):
				continue
			try:
				def _drop(n=n):
					d = frappe.get_doc("POS Invoice", n)
					if d.docstatus == 1:
						d.cancel()
					frappe.delete_doc("POS Invoice", n, force=1, ignore_permissions=True)

				retry(_drop)
			except Exception as e:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN không dọn được {n}: {str(e)[:120]}")
		drop_user()
		# biến thể trước món gốc (ERPNext chặn xóa món gốc còn biến thể); phần còn lại do zz_test_shop("drop") dọn
		for code in frappe.get_all("Item", filters={"variant_of": f"{t}-GV"}, pluck="name"):
			for ip in frappe.get_all("Item Price", filters={"item_code": code}, pluck="name"):
				retry(frappe.delete_doc, "Item Price", ip, force=1, ignore_permissions=True)
			try:
				retry(frappe.delete_doc, "Item", code, force=1, ignore_permissions=True)
			except Exception as e:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN không xóa được biến thể tạm {code}: {str(e)[:120]}")
		zz_test_shop("drop", t)  # Order QR, Pricing Rule, Customer, Item Price, Item <tag>-*, menu, profile...
		if made_attr["name"] and frappe.db.exists("Item Attribute", made_attr["name"]):
			try:
				retry(frappe.delete_doc, "Item Attribute", made_attr["name"], force=1, ignore_permissions=True)
			except Exception as e:  # noqa: BLE001
				frappe.db.rollback()
				print(f"WARN không xóa được Item Attribute tạm {made_attr['name']}: {str(e)[:120]}")
		print(f"KẾT QUẢ: {sum(results)}/{len(results)} PASS")
