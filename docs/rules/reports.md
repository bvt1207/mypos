# Module Rules: Report chuẩn trong card "Reports" (mypos 0.4.0)

> Code: `mypos/setup/report_access.py` (Custom Role), `mypos/setup/roles.py` (`PERMS`: quyền Read / Report trên ref_doctype),
> `mypos/mypos/workspace/mypos_manager/`, `mypos_admin/` (card Reports). Kiểm: `mypos.selfcheck.report_access_check.check_report_access`.
> Đã đọc mã Frappe / ERPNext 16.61 và chạy thật trên site DEV 2026-12-04.

## 1. Report và quyền

| Report (ERPNext) | Loại | ref_doctype | POS MANAGER | System Manager (Admin) | POS CASHIER / POS KITCHEN | Lọc chi nhánh với Manager |
|---|---|---|---|---|---|---|
| POS Register | Script | POS Invoice | Có | Có | Không | **Có** — User Permission POS Profile (`pos_register.py` dùng `get_query(..., ignore_permissions=False)`), đã chạy thật |
| Stock Ledger | Script | Stock Ledger Entry | Có | Có | Không | **Có** — chỉ khi User Permission Warehouse áp cho Stock Ledger Entry (`stock_ledger.py` `get_allowed_docs_for_doctype`), đã chạy thật |
| Stock Projected Qty | Script | Item | Có | Có | Không | **Không** — truy vấn thẳng Bin; Manager thấy tồn MỌI kho (cảnh báo §3) |
| General Ledger | Script | GL Entry | **Không** | Có | Không | Không lọc (`frappe.db.sql`) → chỉ Admin |
| Gross Profit | Script | Sales Invoice | **Không** | Có | Không | Không lọc → chỉ Admin |

Sau này: report riêng của mypos cho sổ cái / lãi gộp có lọc chi nhánh (thay General Ledger / Gross Profit cho Manager).

## 2. Cơ chế (Frappe 16.61)

- Mở report (`frappe.desk.query_report.get_report_doc`, cũng là kiểm tra khi gõ URL `/app/query-report/<tên>`):
  (1) `Report.is_permitted()`: user có một role trong bảng roles; nếu có **Custom Role** cho report thì danh sách đó THAY THẾ bảng gốc;
  (2) quyền **report** trên `ref_doctype`. Script report truy vấn thẳng DB nên các DocType khác (Bin, Account, Warehouse...) không bị kiểm.
- Link Report trên workspace / sidebar hiện theo `DeskViews.get_allowed_reports` (có đọc Custom Role).
- mypos dùng **Custom Role** (không sửa bản ghi Report chuẩn — ERPNext nạp lại Report từ file khi cập nhật). `setup_report_access`
  (after_install / after_migrate): chưa có Custom Role → tạo = roles gốc ∪ role mypos (giữ quyền của role ERPNext khác); đã có → chỉ thêm
  role thiếu. Không xóa role nào.
- Quyền ref_doctype trong `PERMS` (chỉ Read / Report): POS MANAGER — Stock Ledger Entry (Read, Report), Item (+Report), POS Invoice (Report, có từ
  trước); System Manager — Read + Report trên POS Invoice, Sales Invoice, Stock Ledger Entry, GL Entry, Item (DocPerm chuẩn 16.61 không cấp).
- ⚠ Read trên Stock Ledger Entry cho phép Manager mở danh sách `/app/stock-ledger-entry`; có User Permission Warehouse áp cho Stock Ledger Entry thì
  danh sách cũng chỉ còn kho chi nhánh (đã chạy thật). Manager KHÔNG có quyền trên GL Entry.
- Role ERPNext gán thêm cho user (Auditor, Stock User, Sales User, Sales Manager...) cộng thêm quyền: user Manager có các role này mở được
  nhiều report khác (đã chạy thật: 137 report). Hướng dẫn gỡ: `roles.md` §1.

## 3. Giới hạn theo chi nhánh cho Manager (cấu hình, không phải code)

- User Permission (seed `tools/seed` s26 làm cho user thử): Branch + POS Profile (mọi DocType) và **Warehouse của chi nhánh, "Applicable For" =
  Stock Ledger Entry** (cùng Bin, Stock Entry, Stock Reconciliation). Thiếu dòng Stock Ledger Entry → Stock Ledger hiện mọi kho.
- Stock Projected Qty: không có cách chuẩn đặt Warehouse mặc định theo user mà không sửa report lõi (query report chỉ tự điền Company; đã đọc
  `query_report.js`). Manager nên chọn Warehouse của chi nhánh ở bộ lọc; dữ liệu kho khác vẫn xem được.
- Admin / System Manager: không đặt User Permission → thấy mọi chi nhánh.
