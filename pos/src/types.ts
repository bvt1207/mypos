export type OrderType = "Take Away" | "Dine In";

export interface BrandInfo {
	name: string;
	logo: string;
	phone: string;
	address: string;
}

export interface PaymentMode {
	name: string;
	label: string;
	type: string;
	account: string;
	has_account: boolean;
}

export interface PosProfile {
	name: string;
	company: string;
	warehouse: string;
	currency: string;
	customer: string;
	/** Khách vãng lai của POS Profile (custom_walk_in_customer); "" = chưa cấu hình. */
	walk_in_customer?: string;
	/** false -> đơn không chọn khách bị server chặn; hiện banner. */
	walk_in_configured?: boolean;
	selling_price_list: string;
}

export type KitchenStep = "Chưa làm" | "Đã làm" | "Đã hoàn thành";

/** Mục điều hướng: sell = Bán món, orders = Đơn hàng, kitchen = Pha chế. */
export type NavKey = "sell" | "orders" | "kitchen";

export interface PosRoles {
	manager: boolean;
	cashier: boolean;
	kitchen: boolean;
}

export interface KitchenTransition {
	from: KitchenStep;
	to: KitchenStep;
}

export interface PosConfig {
	brand: BrandInfo;
	branch: string;
	profile: PosProfile;
	payment_modes: PaymentMode[];
	warnings?: string[];
	/** Phân quyền theo role, backend tính (pos_api.*_BY_ROLE). Optional để chịu được backend cũ. */
	roles?: PosRoles;
	nav?: NavKey[];
	kitchen_tabs?: KitchenStep[];
	kitchen_transitions?: KitchenTransition[];
	/** Múi giờ site (System Settings), vd. "Asia/Ho_Chi_Minh". */
	time_zone?: string;
	/** Draft kênh khác QR tự hủy sau số phút này (backend pos_invoice_hooks/order_cancel.POS_DRAFT_AUTO_CANCEL_MINUTES). */
	pos_draft_auto_cancel_minutes?: number;
}

export interface MenuSize {
	label: string;
	item_code: string;
	rate: number | null;
}

export interface MenuItem {
	idx: number;
	item_code: string;
	item_name: string;
	item_type: string;
	// Legacy: giá ở cấp item (không dùng cho UI mới — giữ tương thích).
	price?: number | null;
	// Món mới: template + sizes. sizes[0].label rỗng = 1 size (thêm thẳng giỏ).
	template?: boolean;
	name?: string;
	image?: string | null;
	sizes?: MenuSize[];
	/** Nhóm tùy chọn (MYPOS Option Group) server đã giải quyết cho món; variant dùng chung của template. */
	option_groups?: OptionGroup[];
	/** Item Group của món (template -> nhóm của template); dùng cho tab lọc ở lưới món. */
	item_group?: string | null;
	/** Cờ "Gửi pha chế" của dòng MYPOS Menu (0 = giao tại quầy). Chỉ hiển thị; server tự ghi lên đơn. */
	send_to_kitchen?: number;
}

/** Tồn khả dụng của một mã bán (get_stock_availability, docs/rules/stock.md). */
export interface StockInfo {
	/** "stock": món quản lý tồn; "bundle": món có Product Bundle (số ly tối đa theo định mức). */
	kind: "stock" | "bundle";
	qty: number;
	/** 1 = chặn khi vượt; 0 = món cho phép âm (chỉ hiện số). */
	enforce: number;
	/** Tên nguyên liệu đang thiếu cho 1 đơn vị (bundle). */
	short: string[];
}

export interface StockAvailability {
	profile: string;
	v: string;
	warehouse: string;
	items: Record<string, StockInfo>;
}

// ---- Tùy chọn món động (MYPOS Option) — không hardcode tên nhóm/giá trị ----
export type SelectionType = "Chọn 1" | "Chọn nhiều";

export interface OptionValue {
	label: string;
	is_default: number;
	/** Phụ thu mỗi đơn vị (cộng SAU CTKM). Chỉ để hiển thị — số tiền thật do server tính. */
	extra_price?: number;
}

export interface OptionGroup {
	name: string;
	title: string;
	selection_type: SelectionType;
	required: number;
	values: OptionValue[];
}

/** Lựa chọn gửi lên server: group = name của nhóm, value = label. */
export interface CartOption {
	group: string;
	value: string;
}

/** Tùy chọn server trả về trên dòng đơn (đơn cũ: dựng từ cột sugar_level/ice_level). */
export interface LineOption {
	group: string | null;
	group_title: string;
	value: string;
	price: number;
}

export interface MenuGroup {
	name: string;
	menu_name: string;
	price_list: string;
	items: MenuItem[];
}

export interface OrderSummary {
	name: string;
	customer: string;
	customer_name: string;
	/** true = khách vãng lai của POS Profile của đơn (server tính; giao diện không so tên Customer). */
	is_walk_in?: boolean;
	order_type: OrderType;
	/** "POS" (tại quầy) | "QR" (khách tự đặt qua web) */
	order_channel?: string;
	status: string;
	docstatus: number;
	grand_total: number;
	rounded_total: number;
	amount: number;
	currency: string;
	payment_status: string;
	payment_code: string;
	custom_kitchen_status: string;
	buzzer: string;
	buzzer_number: string | null;
	creation: string;
	/** Trả hàng (0.5.0): "" | "Đã trả một phần" | "Đã trả toàn bộ". */
	custom_return_state?: string;
	/** Tổng tiền đã hoàn (dương). */
	custom_returned_amount?: number;
	/** Chỉ ở chứng từ trả (tab "Đã trả"): đơn gốc, người / giờ trả, đã in phiếu chưa. */
	return_against?: string;
	custom_return_by?: string;
	return_by_name?: string;
	custom_return_at?: string;
	custom_receipt_printed?: number;
}

export interface OrderItem {
	item_code: string;
	item_name: string;
	qty: number;
	rate: number;
	amount: number;
}

/** Một chứng từ trả của đơn (get_order_detail.returns). amount = tiền đã hoàn (dương). */
export interface OrderReturn {
	name: string;
	amount: number;
	reason: string;
	by: string;
	at: string;
	/** 1 = phiếu trả đã in. */
	printed?: number;
}

/** Dòng trong hộp "Trả đơn" (return_api.get_return_options). */
export interface ReturnLine {
	row: string;
	item_code: string;
	item_name: string;
	size: string;
	qty: number;
	returned_qty: number;
	remaining_qty: number;
	returnable_qty: number;
	locked: boolean;
	lock_reason: string;
	send_to_kitchen: number;
	is_free_item: number;
	/** Tiền hoàn ước tính / đơn vị (chỉ hiển thị; số thật do preview_return tính). */
	unit_refund: number;
	options?: LineOption[];
}

export interface ReturnOptions {
	invoice_name: string;
	/** partial: chọn từng dòng / số lượng; full_only: chỉ trả toàn bộ phần còn lại; blocked: không trả được. */
	mode: "partial" | "full_only" | "blocked";
	reason: string;
	paid: number;
	refunded: number;
	refundable: number;
	cash_mode: string;
	currency: string;
	lines: ReturnLine[];
}

export interface ReturnResult {
	invoice_name: string;
	return_name: string;
	refund: number;
	return_state: string;
	returned_amount: number;
	idempotent: number;
}

/** Chế độ màn Orders: ca đang mở (mặc định) hoặc lịch sử theo ngày (chỉ MANAGER). */
export type OrdersScope = "shift" | "history";

/** Tham số get_orders / get_orders_summary (pos_api). */
export interface OrdersQuery {
	status?: "all" | "draft" | "paid" | "returned";
	scope?: OrdersScope;
	from_date?: string;
	to_date?: string;
	search?: string;
	limit?: number;
	start?: number;
}

/** get_orders_summary: bộ đếm (COUNT cùng bộ lọc) + ca đang mở + đơn Draft ca trước (chỉ MANAGER). */
export interface OrdersSummary {
	scope: OrdersScope;
	shift: { name: string; period_start_date: string } | null;
	/** returned = số chứng từ trả (tab "Đã trả", 0.5.0). */
	counts: { draft: number; paid: number; returned?: number };
	old_drafts: number;
	from_date: string | null;
	to_date: string | null;
}

export interface OrderPayment {
	mode_of_payment: string;
	amount: number;
	type: string;
	account: string;
}

export interface OrderDetail {
	name: string;
	customer: string;
	customer_name: string;
	/** true = khách vãng lai của POS Profile của đơn (server tính; giao diện không so tên Customer). */
	is_walk_in?: boolean;
	order_type: OrderType;
	order_channel: string;
	status: string;
	docstatus: number;
	payment_status: string;
	payment_code: string;
	custom_kitchen_status: string;
	buzzer: string;
	buzzer_number: string | null;
	grand_total: number;
	amount: number;
	currency: string;
	items: OrderItem[];
	payments: OrderPayment[];
	creation: string;
	order_note?: string;
	discount_amount?: number;
	redeemed_points?: number;
	/** Phần đổi điểm của discount_amount (discount_amount = transaction_discount + loyalty_discount). */
	loyalty_discount?: number;
	/** Giảm trên cả hóa đơn theo luật (Pricing Rule apply_on Transaction) — tách khỏi đổi điểm (2026-12-05). */
	transaction_discount?: number;
	/** Nhãn luật, vd. "5% · Hóa đơn từ 150.000". */
	transaction_discount_label?: string;
	/** Phụ thu tùy chọn món đã lưu trên hóa đơn. */
	total_surcharge?: number;
	/** Trả hàng (0.5.0, docs/rules/returns.md). */
	is_return?: number;
	return_against?: string;
	/** Chỉ ở chứng từ trả: lý do / người / giờ trả. */
	return_reason?: string;
	return_by?: string;
	return_by_name?: string;
	return_at?: string;
	/** Phiếu trả đã in (afterprint) chưa — cùng cơ chế in hóa đơn thường. */
	receipt_printed?: number;
	receipt_printed_at?: string;
	return_state?: string;
	returned_amount?: number;
	returns?: OrderReturn[];
	/** Server tính (chỉ quản lý): còn trả được không + lý do khi không. */
	can_return?: boolean;
	return_block_reason?: string;
}

export interface LoyaltyInfo {
	enrolled: boolean;
	program?: string;
	tier_name?: string;
	loyalty_points?: number;
	total_spent?: number;
	conversion_factor?: number;
	collection_factor?: number;
	max_redeem_points?: number;
}

export interface CreatedOrder {
	invoice_name: string;
	order_type: OrderType;
	grand_total: number;
	amount: number;
	currency: string;
	qty_sum: number;
	buzzer_number: string | null;
}

export interface QrInfo {
	invoice_name: string;
	payment_code: string;
	qr_url: string;
	amount: number;
	payment_status: string;
	idempotent: boolean;
}

export interface StatusBoardRow {
	invoice_name: string;
	customer_name: string;
	/** true = khách vãng lai của POS Profile của đơn (server tính; giao diện không so tên Customer). */
	is_walk_in?: boolean;
	order_type: OrderType;
	kitchen_status: string;
	buzzer_number: string | null;
	last_updated: string;
}

/** Một dòng màn theo dõi đơn /pos/status (server đã rút gọn; không có tên đầy đủ / SĐT / tiền / món). */
export interface OrderStatusEntry {
	/** Mã gọi khách, cùng quy tắc shortOrderNo: "#00088". */
	code: string;
	/** Tên gọi rút gọn (từ cuối, ≤ 12 ký tự); "" = chỉ hiện mã. */
	name: string;
	/** "Mang đi" | "Tại quán" | "Thẻ bàn 12". */
	label: string;
	/** Thời điểm sắp xếp (cột trái: creation; cột phải: kitchen_done_at hoặc creation). */
	at: string;
	/** Món: CHỈ tên + số lượng (server gộp cùng tên, tối đa 12). Không giá / tùy chọn / ghi chú. */
	items: Array<{ name: string; qty: number }>;
	/** Số món server không trả (vượt giới hạn). */
	items_more: number;
}

export interface OrderStatusBoard {
	profile: string;
	v: string;
	preparing: OrderStatusEntry[];
	ready: OrderStatusEntry[];
	/** Số đơn vượt giới hạn server (không trả chi tiết). */
	more: { preparing: number; ready: number };
}

export interface OrderStatusConfig {
	profile: string;
	/** Chỉ quản lý: POS Profile đang bật để chọn. */
	profiles: string[];
	brand: { name: string; logo: string };
}

export interface CartLine {
	item_code: string;
	item_name: string;
	item_type: string;
	price: number;
	qty: number;
	// Tùy chọn đã chọn (chuẩn hóa theo thứ tự cấu hình) + nhóm áp dụng cho món (để vẽ chip).
	options: CartOption[];
	option_groups: OptionGroup[];
	// Size đã chọn (label + item_code variant).
	size?: string | null;
	// Price List của menu đang dùng (khi tạo đơn).
	price_list?: string;
	note?: string;
}

export interface CustomerOption {
	name: string;
	customer_name: string;
	mobile_no?: string | null;
}

export interface OrderItem {
	item_code: string;
	item_name: string;
	qty: number;
	rate: number;
	amount: number;
	// Cột cũ (chỉ đọc, đơn cũ) — hiển thị dùng `options`.
	sugar_level?: string;
	ice_level?: string;
	options?: LineOption[];
	size?: string;
	price_list_rate?: number;
	discount_percentage?: number;
	pricing_rules?: string[];
	/** 0 = món không qua pha chế (lấy tại quầy): không in tem ly / phiếu pha chế. */
	send_to_kitchen?: number;
	/** Tên dòng POS Invoice Item + số lượng đã trả (0.5.0). */
	row?: string;
	returned_qty?: number;
	is_free_item?: number;
}

export interface PricingPreviewItem {
	item_code: string;
	qty: number;
	price_list_rate: number;
	rate: number;
	discount_percentage: number;
	saved: number;
	rules: { name: string; title: string }[];
	is_free_item: number;
	/** Tên hiển thị do server trả; dòng tặng: "<tên món gốc> · <size>" (dòng tặng không có trong menu). */
	item_name?: string;
}

export interface PricingPreview {
	items: PricingPreviewItem[];
	total_before: number;
	total_discount_rules: number;
	loyalty_discount: number;
	/** Giảm trên cả hóa đơn theo luật (Pricing Rule apply_on Transaction) — tách khỏi đổi điểm (2026-12-05). */
	transaction_discount?: number;
	/** Nhãn luật, vd. "5% · Hóa đơn từ 150.000". */
	transaction_discount_label?: string;
	/** Tổng phụ thu tùy chọn món (dòng "Phụ thu" kiểu Actual, sau CTKM). */
	total_surcharge?: number;
	grand_total: number;
	max_redeem_points: number;
}

export interface KitchenItem {
	item_code: string;
	item_name: string;
	qty: number;
	/** 0 = món lấy tại quầy (màn Pha chế chỉ ghi chú). Thiếu (server cũ) = 1. */
	send_to_kitchen?: number;
	sugar_level?: string;
	ice_level?: string;
	options?: LineOption[];
}

export interface KitchenOrder {
	name: string;
	customer_name: string;
	/** true = khách vãng lai của POS Profile của đơn (server tính; giao diện không so tên Customer). */
	is_walk_in?: boolean;
	order_type: OrderType;
	order_channel?: string;
	kitchen_status: KitchenStep;
	buzzer_number: string | null;
	order_note: string | null;
	creation: string;
	/** Món cần pha chế (cờ "Gửi pha chế" = 1). Màn Pha chế tách ở client (splitKitchenItems). */
	items: KitchenItem[];
	/** Món lấy tại quầy (cờ = 0): chỉ ghi chú để thu ngân giao cùng, không in tem. */
	counter_items?: KitchenItem[];
}
/** Đơn chờ phục vụ (get_serve_queue): tại quầy, đã thanh toán, pha chế "Đã làm". Dine In = mang tới thẻ bàn. */
export interface ServeQueueItem {
	name: string;
	order_type: OrderType;
	/** Số thẻ bàn (Dine In); Take Away = null. */
	buzzer_number: string | null;
	/** "" khi khách vãng lai của POS Profile — hiện mã ngắn của đơn. */
	customer_name: string;
	/** true = khách vãng lai của POS Profile của đơn (server tính; giao diện không so tên Customer). */
	is_walk_in?: boolean;
	item_count: number;
	/** 2 món đầu, dạng "Tên xN". */
	items_preview: string[];
	/** Số dòng món còn lại ngoài items_preview. */
	more_lines: number;
	done_at: string | null;
	/** Số giây từ lúc "Đã làm" tới lúc server trả (không dựa vào đồng hồ máy quầy). */
	waiting_seconds: number;
}
/** Thẻ bàn (tên kỹ thuật buzzer, DocType MYPOS Buzzer). status/available tính theo đơn còn giữ. */
export interface BuzzerOption {
	name: string;
	buzzer_number: string;
	status: string;
	branch: string;
	available: boolean;
	used_by: string | null;
}
// ---------------------------------------------------------------------------
// Màn khách (/pos/customer) — customer_display_api.py
// ---------------------------------------------------------------------------

export interface CustomerDisplayConfig {
	brand: Partial<BrandInfo>;
	currency: string;
	pos_profile: string;
	banners: { title: string; image: string }[];
}

export type CustomerDisplayPhase = "idle" | "cart" | "order" | "qr" | "paid";

export interface CustomerDisplayLine {
	item_name: string;
	size: string;
	qty: number;
	options: LineOption[];
	price_list_rate: number;
	rate: number;
	/** Thành tiền dòng đã gồm phụ thu tùy chọn (server tính). */
	amount: number;
	is_free_item: number;
}

export interface CustomerDisplayOrder {
	invoice?: string;
	order_type?: string;
	currency: string;
	lines: CustomerDisplayLine[];
	totals: {
		total_before: number;
		total_discount_rules: number;
		total_surcharge: number;
		loyalty_discount: number;
		transaction_discount?: number;
		transaction_discount_label?: string;
		redeemed_points: number;
		grand_total: number;
		amount_due: number;
		amount_total: number;
	};
	customer: { name: string; is_walk_in: boolean; tier_name: string; loyalty_points: number | null };
	paid?: boolean;
}

export interface CustomerDisplayState {
	v: number;
	unchanged?: boolean;
	phase?: CustomerDisplayPhase;
	order?: CustomerDisplayOrder;
	qr?: { qr_url: string; amount: number; payment_code: string };
	paid_at?: string;
}
