// POS Shift Report — mỗi dòng một ca POS (mypos 0.4.0). Quyền + gắn hóa đơn vào ca: pos_shift_report.py, docs/rules/reports.md §5.
// Bộ lọc chỉ là tiện lợi; giới hạn chi nhánh thật nằm ở server (User Permission POS Profile / Branch).
frappe.query_reports["POS Shift Report"] = {
	filters: [
		{
			fieldname: "branch",
			label: __("Branch"),
			fieldtype: "Link",
			options: "Branch",
			// Mặc định: Branch của user (User Permission Branch, khi chỉ có một).
			default: (() => {
				const perms = (frappe.defaults.get_user_permissions() || {}).Branch || [];
				return perms.length === 1 ? perms[0].doc : "";
			})(),
			on_change: () => {
				frappe.query_report.set_filter_value("pos_profile", "");
			},
		},
		{
			fieldname: "pos_profile",
			label: __("POS Profile"),
			fieldtype: "Link",
			options: "POS Profile",
			get_query: () => {
				const branch = frappe.query_report.get_filter_value("branch");
				return { filters: branch ? { branch } : {} };
			},
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -6),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "cashier",
			label: __("Cashier"),
			fieldtype: "Link",
			options: "User",
			// Chỉ thu ngân của POS Profile được xem (server lọc theo quyền); POS MANAGER không có Read trên User.
			get_query: () => ({
				query: "mypos.mypos.report.pos_shift_report.pos_shift_report.get_cashiers",
				filters: {
					branch: frappe.query_report.get_filter_value("branch"),
					pos_profile: frappe.query_report.get_filter_value("pos_profile"),
				},
			}),
		},
		{
			fieldname: "shift_status",
			label: __("Shift Status"),
			fieldtype: "Select",
			options: ["All", "Open", "Closed"],
			default: "All",
		},
		{
			fieldname: "group_by",
			label: __("Group By"),
			fieldtype: "Select",
			options: ["Shift", "Day", "Cashier", "POS Profile", "Branch"],
			default: "Shift",
		},
	],
	// Dòng Total do server thêm cuối bảng (is_total_row, 0.5.0): in đậm, cột đầu hiện "Total" (không thành link; Group By Day là cột
	// Date nên server để trống giá trị). Không dùng add_total_row của Frappe: nó cộng cả cột Average.
	formatter(value, row, column, data, default_formatter) {
		if (data && data.is_total_row) {
			if (column.fieldname === "opening" || column.fieldname === "group") {
				return `<b>${__("Total")}</b>`;
			}
			const formatted = default_formatter(value, row, column, data);
			return formatted ? `<b>${formatted}</b>` : formatted;
		}
		return default_formatter(value, row, column, data);
	},
};
