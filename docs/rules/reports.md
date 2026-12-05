# Module Rules: Report trong card "Reports" (mypos 0.4.0)

> Code: `mypos/setup/report_access.py` (Custom Role), `mypos/setup/roles.py` (`PERMS`), report bọc
> `mypos/mypos/report/branch_stock_projected_qty/`, workspace `mypos_manager` / `mypos_admin` (card Reports).
> Kiểm: `mypos.selfcheck.report_access_check.check_report_access` (tự dựng 2 chi nhánh thử, không SKIP vì thiếu dữ liệu).
> Đã đọc mã Frappe / ERPNext 16.61 và chạy thật trên site DEV 2026-12-04 (Manager tạm chi nhánh Lê Lợi / Nguyễn Huệ).

## 1. Report, quyền, giới hạn chi nhánh

| Report | ref_doctype | POS MANAGER | System Manager (Admin) | Cashier / Kitchen | Giới hạn chi nhánh với Manager (đã chạy thật) |
|---|---|---|---|---|---|
| POS Register | POS Invoice | Có | Có | Không | User Permission POS Profile (`get_query(ignore_permissions=False)`) |
| Stock Ledger | Stock Ledger Entry | Có | Có | Không | User Permission Warehouse áp cho Stock Ledger Entry (`stock_ledger.py` `get_allowed_docs_for_doctype`); lọc sang kho khác → 0 dòng |
| General Ledger | GL Entry | Có | Có | Không | `build_match_conditions("GL Entry")`: User Permission Account (6 TK chi nhánh) + Cost Center áp cho GL Entry |
| Gross Profit | Sales Invoice | Có | Có | Không | `build_match_conditions("Sales Invoice")`: User Permission POS Profile + Cost Center áp cho Sales Invoice (đầu phiếu) |
| Stock Projected Qty — bản bọc `Branch Stock Projected Qty` (link của Manager) | Item | Có | Có (không có trong card Admin) | Không | Report của mypos: gọi `execute` chuẩn, ép kho theo User Permission Warehouse áp cho Bin (§4) |
| POS Shift Report (mypos, §5) | POS Opening Entry | Có | Có | Không | Trong report: chỉ POS Profile đọc được theo User Permission (`frappe.get_list`); lọc Branch / POS Profile ngoài quyền → lỗi quyền |
| Stock Projected Qty — chuẩn (link của Admin) | Item | **Không** | Có | Không | Không áp quyền (truy vấn thẳng Bin) → chỉ Admin |
| Purchase Order Analysis (0.5.0) | Purchase Order | Có | Có | Không | `build_match_conditions("Purchase Order")`: User Permission Warehouse / Cost Center trên đầu phiếu (hook bắt buộc điền, `roles.md` §10); đã chạy thật 2026-12-05 (Manager NH chỉ thấy PO của NH) |

Danh sách Desk dưới Manager (chạy thật): `/app/gl-entry`, `/app/sales-invoice`, `/app/stock-ledger-entry`, `/app/bin` chỉ còn dữ liệu chi nhánh mình.

## 2. Giới hạn đã biết (chấp nhận, quyết định 2026-12-04)

- **General Ledger của Manager là sổ THEO CHI NHÁNH, không phải sổ đầy đủ**: chỉ các dòng trên 6 tài khoản riêng của chi nhánh. Dòng trên tài khoản
  dùng chung toàn công ty (Debtors, Stock Adjustment, Temporary Opening...) KHÔNG hiện (vd. công nợ của hóa đơn gộp). Sổ đầy đủ: Admin.
- **Gross Profit / danh sách Sales Invoice**: "Apply Strict User Permissions" = 0 (giữ nguyên, không bật) → Sales Invoice có `cost_center` hoặc
  `pos_profile` TRỐNG lọt qua User Permission, Manager mọi chi nhánh thấy. Hóa đơn từ POS luôn có cả hai (gộp khi đóng ca). Sales Invoice tạo tay
  ngoài POS: nhớ điền Cost Center + POS Profile. Selfcheck R5 in WARN khi phát hiện.
- Thiếu User Permission ở Manager nào → report tương ứng hiện mọi chi nhánh (User Permission là cấu hình theo user; `roles.md` §1). Selfcheck R5 liệt kê.
- Sau này: report riêng của mypos cho sổ / lãi gộp có lọc chi nhánh đầy đủ (gồm tài khoản dùng chung).

## 3. Cơ chế (Frappe 16.61)

- Mở report (`frappe.desk.query_report.get_report_doc`, cũng là kiểm tra khi gõ URL `/app/query-report/<tên>`): (1) `Report.is_permitted()` —
  role trong bảng roles, nếu có **Custom Role** thì danh sách đó THAY THẾ bảng gốc; (2) quyền **report** trên `ref_doctype`. Script report truy vấn thẳng
  DB nên DocType khác không bị kiểm; giới hạn dữ liệu chỉ có khi report tự áp User Permission (bảng §1).
- Link Report trên workspace / sidebar hiện theo `DeskViews.get_allowed_reports` (có đọc Custom Role).
- `setup_report_access` (after_install / after_migrate): chưa có Custom Role → tạo = roles gốc ∪ role mypos; đã có → thêm role thiếu; gỡ đúng các role
  trong `REPORT_ROLES_REMOVE` (POS MANAGER khỏi Stock Projected Qty chuẩn). Không sửa bản ghi Report chuẩn (ERPNext nạp lại từ file khi cập nhật).

## 4. Stock Projected Qty cho Manager: report bọc `Branch Stock Projected Qty`

- **Giống report chuẩn**: bộ lọc Company, Warehouse, Item, Item Group, Brand, Include UOM chép nguyên văn từ
  `erpnext/stock/report/stock_projected_qty/stock_projected_qty.js`; cột và số liệu = `execute()` gốc (gọi thẳng). Selfcheck R6 so danh sách bộ lọc
  với file gốc và so từng dòng + tổng `projected_qty` giữa bản bọc và bản chuẩn cùng kho.
- **Giới hạn** (trong `execute`, nên áp cho mọi đường: xem trang, Export, prepared report): System Manager không giới hạn. Người khác:
  kho được phép = User Permission Warehouse áp cho Bin; ô Warehouse chỉ gợi ý kho được phép, chỉ 1 kho thì chọn sẵn; không chọn kho → áp toàn bộ
  kho được phép; chọn kho ngoài quyền → lỗi quyền; không có kho nào → 0 dòng + thông báo. Dòng kết quả luôn lọc lại theo kho được phép.
- **Tên**: tên Report là khóa chính nên phải khác bản chuẩn → `Branch Stock Projected Qty` (không chữ MYPOS). Người dùng thấy "Stock Projected Qty" ở:
  nhãn link card Reports (MYPOS Manager), tiêu đề trang (`onload`: `page.set_title`, tiêu đề tab). Vẫn thấy tên nội bộ ở: **URL**
  (`/app/query-report/Branch Stock Projected Qty`), **danh sách Report** (`/app/report`), ô tìm kiếm (awesomebar), menu "related reports" nếu có,
  tên file khi Export. [Inference] Breadcrumb lấy theo module của report (MYPOS), không hiện tên report.
- Phụ thuộc chữ ký `execute(filters)` và `get_columns()` của ERPNext (selfcheck R6 bắt khi đổi).
- **Hướng đã cân nhắc, KHÔNG dùng**: ghi đè server cho report chuẩn (vd. `override_whitelisted_methods` cho `frappe.desk.query_report.run`).
  Rủi ro: Export (`query_report.export_query`) và prepared report (`prepared_report.py` gọi `generate_report_result`) KHÔNG đi qua `run` → vẫn lộ
  dữ liệu; hook ghi đè là toàn cục — mọi report đều đi qua hàm của mypos, xung đột với app khác cũng ghi đè cùng hàm (Frappe lấy hook cuối);
  chữ ký `run` đổi theo phiên bản Frappe. Monkeypatch `execute` của ERPNext: ảnh hưởng mọi nơi gọi hàm đó, mất khi ERPNext đổi module. Report bọc
  an toàn hơn vì giới hạn nằm ở chính `execute` của report được gọi.

## 5. POS Shift Report (`mypos/mypos/report/pos_shift_report/`)

- Bộ lọc: Branch (mặc định: Branch của user khi User Permission chỉ có một), POS Profile (gợi ý theo Branch), From / To Date (mặc định 7 ngày gần
  nhất, tối đa 92 ngày), Cashier, Shift Status (All / Open / Closed). Ca thuộc khoảng ngày theo **giờ mở ca** (`period_start_date`).
- **Gắn hóa đơn vào ca — đúng như ERPNext đóng ca** (`pos_closing_entry.build_invoice_query`, đã đọc mã 16.61):
  - Ca đã đóng (POS Closing Entry đã submit): đúng danh sách `POS Closing Entry.pos_invoices` — vẫn đúng sau khi hóa đơn gộp thành Sales Invoice.
  - Ca đang mở: POS Invoice cùng POS Profile, `owner` = Cashier của ca, docstatus 1, chưa gộp, Timestamp(`posting_date`, `posting_time`) trong
    [giờ mở ca, hiện tại]. Đơn QR được tạo dưới user của ca nên thuộc ca.
  - Biên: đơn nháp không tính; "Cancelled Invoices" = POS Invoice docstatus 2 (nháp hủy hoặc thu rồi hủy) cùng profile + owner, posting trong khoảng
    ca; đơn trả hàng không đếm vào số hóa đơn nhưng có trong tổng (số âm) như phiếu đóng ca; ca qua nửa đêm so theo mốc thời gian đầy đủ; hóa đơn
    ngoài giờ ca không thuộc ca nào. Một user mở ca ở 2 POS Profile cùng lúc: ERPNext chặn.
- **Group By** (Shift mặc định | Day | Cashier | POS Profile | Branch): cộng dồn các dòng ca theo nhóm (Day = ngày mở ca) — số ca, số hóa đơn,
  đơn hủy, Total, Cash, Bank / QR, Average = Total / số hóa đơn của nhóm; không có cột Opening / Closing / giờ / thời lượng. Ô tóm tắt và biểu đồ
  theo giờ KHÔNG đổi theo Group By (luôn tính trên toàn bộ ca của bộ lọc). Quyền như chế độ Shift (gộp sau khi lọc POS Profile được phép).
- **Ô Cashier**: gợi ý qua `get_cashiers` — chỉ user thuộc Applicable for Users hoặc từng mở ca ở POS Profile được xem (theo Branch / POS Profile đang
  lọc). POS MANAGER chỉ có **Select** trên User, không Read (Read sẽ mở chi tiết mọi user: email / SĐT / IP — đã thử thật).
  Đã chạy thật (2026-12-05): Frappe 16.61 cho role **Desk User** (mọi System User) Select trên User SẴN → dù mypos không cấp, Manager vẫn thấy
  **danh sách tên + họ tên** mọi user (kể cả chi nhánh khác, System Manager; trừ Administrator / Guest) ở `/app/user` và ở ô Link User chung
  (`search_link`, `user_query`: tên + họ tên). KHÔNG mở được chi tiết user khác (email / SĐT / IP / roles). Selfcheck S6 in WARN khi gặp.
  Muốn ẩn cả tên: User Permission loại User theo nhân viên chi nhánh (chưa làm).
- Tiền: Total Amount = tổng `grand_total` (sau CTKM + phụ thu, trước làm tròn); Cash = thanh toán Mode of Payment loại Cash − `change_amount`;
  Bank / QR = mọi loại khác. Average = Total / số hóa đơn.
- Biểu đồ: cột số hóa đơn theo giờ 0-23 của `posting_time` (giờ site Asia/Ho_Chi_Minh). Doanh thu theo giờ không vẽ chung trục (cột số hóa đơn sẽ
  không đọc được) mà đưa vào report_summary: giờ cao điểm theo số hóa đơn và theo doanh thu.
- Quyền: roles trong file JSON (POS MANAGER, System Manager); ref_doctype POS Opening Entry (+Report trong PERMS). Không phải System Manager: chỉ POS
  Profile đọc được theo User Permission; lọc Branch / POS Profile ngoài quyền → lỗi quyền. Truy vấn qb có tham số.
- Kiểm: `mypos.selfcheck.pos_shift_report_check.check_pos_shift_report`.

## 6. Trả đơn trong POS Shift Report (0.5.0)

Cột **Returns** (số chứng từ trả của ca) và **Returns Amount** (tổng âm); Number of Invoices và biểu đồ theo giờ chỉ đếm hóa đơn bán; Total Amount
và Cash là số ròng sau trả (Cash = dòng thanh toán Cash, gồm dòng âm của chứng từ trả); Average = doanh số bán / số hóa đơn bán. Chứng từ trả do
thu ngân của ca sở hữu (`returns.md` §4) nên được gắn đúng ca, kể cả ca đang mở. Ô tóm tắt thêm "Returns" (7 ô).

## 7. Dòng Total của POS Shift Report + Loyalty Point Entry (0.5.0)

- **Dòng Total** (`pos_shift_report.total_row`): server tự thêm MỘT dòng cuối (cờ `is_total_row`) ở mọi Group By, cùng bộ lọc + quyền: cộng Number of
  Invoices, Cancelled, Returns, Returns Amount, Total Amount, Cash, Bank / QR (+ Shifts khi nhóm); **Average Invoice Value tính lại** = tổng bán / tổng
  số hóa đơn bán; cột ca / thời gian / Duration để trống. Khớp ô tóm tắt. Nhãn "Total" ở cột đầu (Group By Day: cột Date → nhãn chỉ ở formatter .js,
  Excel export ô trống). Không dùng `add_total_row` của Frappe (cộng cả cột Average, ở cả client lẫn Excel export — đã đọc mã 16.61).
  Hạn chế: bấm sắp xếp cột trên bảng làm dòng Total đổi chỗ (dữ liệu tự thêm, không phải footer của datatable).
- **Loyalty Point Entry** (link ở card Menu & Promotions): Manager chỉ Read, chỉ dòng của hóa đơn thuộc POS Profile mình (`roles.md` §10). Khách
  hàng dùng chung toàn công ty: điểm của khách ở chi nhánh khác KHÔNG hiện với Manager; Admin thấy hết.
