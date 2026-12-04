// MYPOS Stock Projected Qty — bọc report chuẩn "Stock Projected Qty", kho giới hạn theo chi nhánh ở server (mypos 0.4.0).
// Bộ lọc giống report chuẩn; ô Warehouse gợi ý theo Company (danh sách kho đã lọc theo User Permission của user).
frappe.query_reports["MYPOS Stock Projected Qty"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "warehouse",
			label: __("Warehouse"),
			fieldtype: "Link",
			options: "Warehouse",
			get_query: () => ({
				filters: { company: frappe.query_report.get_filter_value("company"), is_group: 0 },
			}),
		},
		{
			fieldname: "item_code",
			label: __("Item"),
			fieldtype: "Link",
			options: "Item",
			get_query: () => ({ query: "erpnext.controllers.queries.item_query" }),
		},
		{ fieldname: "item_group", label: __("Item Group"), fieldtype: "Link", options: "Item Group" },
		{ fieldname: "brand", label: __("Brand"), fieldtype: "Link", options: "Brand" },
		{ fieldname: "include_uom", label: __("Include UOM"), fieldtype: "Link", options: "UOM" },
	],
};
