// Branch Stock Projected Qty — report "Stock Projected Qty" chuẩn của ERPNext, dữ liệu giới hạn theo kho chi nhánh (mypos 0.4.0).
// Bộ lọc CHÉP NGUYÊN VĂN từ erpnext/stock/report/stock_projected_qty/stock_projected_qty.js (selfcheck so danh sách với file gốc),
// chỉ khác: ô Warehouse chỉ gợi ý kho được phép + tự chọn khi chỉ có 1 kho; tiêu đề trang "Stock Projected Qty".
// Giới hạn thật nằm ở server (branch_stock_projected_qty.py::execute).
const MYPOS_SPQ_TITLE = "Stock Projected Qty";
const MYPOS_SPQ_METHOD =
	"mypos.mypos.report.branch_stock_projected_qty.branch_stock_projected_qty.get_allowed_warehouses";

frappe.query_reports["Branch Stock Projected Qty"] = {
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
			get_query: () => {
				const filters = { company: frappe.query_report.get_filter_value("company") };
				const allowed = frappe.query_report.mypos_allowed_warehouses;
				if (allowed && allowed.restricted) filters.name = ["in", allowed.warehouses];
				return { filters };
			},
		},
		{
			fieldname: "item_code",
			label: __("Item"),
			fieldtype: "Link",
			options: "Item",
			get_query: function () {
				return {
					query: "erpnext.controllers.queries.item_query",
				};
			},
		},
		{
			fieldname: "item_group",
			label: __("Item Group"),
			fieldtype: "Link",
			options: "Item Group",
		},
		{
			fieldname: "brand",
			label: __("Brand"),
			fieldtype: "Link",
			options: "Brand",
		},
		{
			fieldname: "include_uom",
			label: __("Include UOM"),
			fieldtype: "Link",
			options: "UOM",
		},
	],

	onload(report) {
		// Tiêu đề hiển thị giống report chuẩn (tên Report nội bộ chỉ còn ở URL / danh sách Report).
		report.page.set_title(__(MYPOS_SPQ_TITLE));
		document.title = __(MYPOS_SPQ_TITLE);
		return frappe.call({ method: MYPOS_SPQ_METHOD }).then((r) => {
			const allowed = r.message || { restricted: false, warehouses: [] };
			report.mypos_allowed_warehouses = allowed;
			if (allowed.restricted && allowed.warehouses.length === 1 && !report.get_filter_value("warehouse")) {
				report.set_filter_value("warehouse", allowed.warehouses[0]);
			}
		});
	},
};
