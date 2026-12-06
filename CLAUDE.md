# CLAUDE.md — app MYPOS

Đọc trước khi sửa code trong repo này.

- Sản phẩm: POS F&B dùng chung (white-label) trên ERPNext v16. **Không hardcode** tên quán, logo, màu thương hiệu: mọi thông tin
  thương hiệu đọc từ `Branch` (chi nhánh của `POS Profile.branch`).
- Kiến trúc, cấu trúc thư mục, mục lục quy tắc: [docs/README.md](docs/README.md).
- Quy ước code (tên DocType / field, module `MYPOS`, checklist DocType JSON, hook, import path `mypos.mypos.*`): [docs/code-standards.md](docs/code-standards.md).
- Quy tắc nghiệp vụ từng phần: `docs/rules/*.md` — đọc file tương ứng trước khi sửa phần đó.
- Cài / cấu hình: [docs/install.md](docs/install.md); triển khai: [docs/deploy.md](docs/deploy.md); script tự kiểm: [docs/testing.md](docs/testing.md).

Nguyên tắc không được vi phạm:

1. Giữ nguyên DocType lõi ERPNext; giao dịch là `POS Invoice`. Chỉ mở rộng bằng DocType `MYPOS *` (module `MYPOS`) hoặc Custom Field
   trên DocType chuẩn (khai báo trong `fixtures` của `hooks.py`, file trong `mypos/fixtures/`).
2. Trạng thái pha chế ở `custom_kitchen_status`, chỉ đặt khi `POS Invoice.status == "Paid"`; không đụng field `status` gốc.
3. Quyền của 3 role MYPOS: CHỈ ở `mypos/setup/roles.py` (`PERMS`), không dùng fixture Custom DocPerm.
4. Code ghi `POS Invoice` bằng `set_value` / SQL phải gọi `change_feed.bump(pos_profile)` (`docs/rules/realtime.md`).
5. Thay đổi cần chạy trên site đang có dữ liệu → viết patch mới trong `mypos/patches/` + `patches.txt`; thiết lập cho site cài mới →
   `mypos/setup/install.py` (`install-app` không chạy patch).
6. Không commit secret (API key SePay, `site_config.json`), không commit output build (`mypos/public/pos`, `mypos/public/order`).
7. Desk dùng màn **Apps** (mặc định Frappe 16.61): ô MYPOS qua hook `add_to_apps_screen` (không khai `route`; điểm đến = mục đầu tiên của
   Sidebar "MYPOS" sau lọc quyền, Sidebar xếp Admin, Manager, Cashier, Kitchen). Rail trái: Dock `mypos/dock/mypos/mypos.json` MỘT dòng
   Sidebar "MYPOS"; lọc role chỉ ở mục Workspace của Sidebar (mục DocType / URL không lọc role → không đưa vào Sidebar). Không dùng Desktop Icon.

## Trạng thái (2026-12-05, bản 0.5.0)

- Chạy trên frappe / erpnext **16.61.0** (yêu cầu `>=16.50, <17`, không cần HRMS). Bộ selfcheck **36 test PASS** (bản 0.5.0, Van báo Pass 2026-12-05; 34 bản 0.4.0 ngày 2026-12-04; 31/31 bản 0.3.0 ngày 2026-11-29; bản 0.3.1 Van báo Pass 2026-11-30; trước 25/25, 23/23, 22/22) trên site mới
  (`mypos.selfcheck.check_everything.check_everything`), gồm 16 test ghi dữ liệu chạy trên "quán thử" `ZZTEST-*` tự dựng / tự dọn.
- Sửa cho ERPNext 16.61: tự mở ca điền `balance_details` (`docs/rules/roles.md` §2b); giữ CTKM theo tổng qty mỗi mã khi lưu đơn bằng hook
  `validate` của POS Invoice (`docs/rules/options.md` §7).
- 2026-11-28: Mode of Payment CHỈ lấy từ bảng Payments của POS Profile (Default trước, rồi thứ tự dòng; tiền mặt = mode Cash,
  QR / webhook / `/order` = mode Bank của profile; thiếu -> lỗi rõ); `get_menu_items` mặc định theo Price List bán của profile
  (`docs/rules/pos_profile.md` §1b, `docs/rules/menu.md` §6).
- 2026-11-28 (0.2.0): webhook SePay chỉ nhận chữ ký **HMAC-SHA256** (`X-SePay-Signature` / `X-SePay-Timestamp`, secret ở
  `Branch.sepay_webhook_secret`), chống phát lại; field SePay cũ đã xóa (patch `v1_remove_sepay_api_key`); thêm `sepay_hmac_check`,
  `remove_api_key_patch_check` → 25 test (`docs/rules/sepay.md` §1, `CHANGELOG.md`). Nâng cấp: migrate + điền secret + đổi webhook SePay.
- 2026-11-29 (0.3.0): tồn khả dụng trên `/pos` (kho của POS Profile; món bundle = số ly tối đa theo định mức), chặn bán vượt tồn ở server
  (khóa Bin, độc lập Allow Negative Stock), đơn nháp giữ chỗ; cờ "Gửi pha chế" trên dòng MYPOS Menu (đơn không có món pha chế → "Đã làm"
  ngay); 6 selfcheck mới → 31 test (`docs/rules/stock.md`, `CHANGELOG.md`). Nâng cấp: migrate + npm run build + bench build + restart.
- 2026-11-30 (0.3.1): Dock "mypos" (rail trái Desk Frappe 16.61, một dòng Sidebar MYPOS); bỏ 4 Desktop Icon + `desktop_icon_check`,
  thêm `dock_check` (vẫn 31 test; `docs/rules/workspace.md` §2). Đã test Pass trên bench DEV (2026-11-30). Nâng cấp: migrate + clear-cache; bench cũ xóa tay `apps/mypos/mypos/desktop_icon/`.
- 2026-12-04 (sửa lỗi, không đổi phiên bản): dòng hàng tặng hiện tên món (biến thể "<món gốc> · <size>") thay vì mã, ở mọi màn (`pos_api._gift_names`,
  `docs/rules/options.md` §7); thêm `gift_name_check` → 32 test. Van báo Pass. Nâng cấp: `npm run build` + `bench build --app mypos` + restart.
- 2026-12-04 (0.4.0, Van báo Pass trên bench DEV, gồm 34 selfcheck): POS Shift Report + card Reports (6 report) cho Manager / Admin, Custom Role + PERMS, report bọc Branch Stock Projected Qty (hiển thị "Stock Projected Qty"), Manager chỉ
  POS MANAGER + User Permission theo chi nhánh (`docs/rules/reports.md`, `roles.md` §1); `report_access_check`, `pos_shift_report_check` → 34 test.
- 2026-12-05 (vẫn 0.4.0, sau tag): POS Shift Report Group By + ô Cashier theo chi nhánh; POS MANAGER chỉ Select trên User; setup quyền không còn tự
  bật Read cho dòng mới (`PERMS_REVOKE` tắt Read POS MANAGER / User). Van báo Pass. Cùng ngày: khuyến mãi giảm trên cả hóa đơn tính từ xem trước
  (`docs/rules/options.md` §10). Ranh giới 0.4.0 = commit `cd20895`.
- 2026-12-05 (0.5.0, Van báo Pass): **trả đơn** ở màn Đơn hàng — POS CASHIER + quản lý (POS KITCHEN không), chỉ ca đang mở, hoàn CHỈ tiền mặt, theo dòng
  (món pha chế chỉ khi Chưa làm / Không thực hiện được), hàng tặng / đổi điểm chỉ trả toàn bộ, chặn chứng từ trả ngoài MYPOS; tab **"Đã trả"** (chứng từ trả),
  phiếu trả bắt buộc in như hóa đơn; POS Shift Report cột Returns; `return_order_check` → 36 test (`docs/rules/returns.md`, `CHANGELOG.md`).
  Nâng cấp: migrate + clear-cache + npm run build + bench build + restart; POS Profile phải có mode Cash.
- 2026-12-05 (vẫn 0.5.0, sau tag v0.5.0, Van báo Pass; 37 test PASS): POS MANAGER mua hàng (PO có Cancel / Amend — ngoại lệ duy nhất; PR / PI / Payment Entry), hook đầu phiếu
  Kho / Cost Center theo chi nhánh, Loyalty Point Entry lọc theo POS Profile, card Purchasing + Purchase Order Analysis, dòng Total POS Shift Report;
  `purchase_access_check` → 37 test (`docs/rules/roles.md` §10, `reports.md` §7). User Permission Manager mở rộng (seed s26).
  Cùng ngày: POS Shift Report ô Cashier Autocomplete (sửa lỗi quyền User của Manager), hai cơ sở tiền có nhãn, giờ làm Duration / Hours / Check
  (ca mở không cộng, Long > 12h, Zero < 1 phút, Overlap, hợp khoảng theo thu ngân) (`reports.md` §5, §8 giờ pha chế — chưa làm).
  Cùng ngày (Van báo Pass): workspace MYPOS Manager có Loyalty Program — Manager chỉ xem (S R sẵn có, không W / C), `purchase_access_check` P10.
- 2026-12-06 (vẫn 0.5.0): chỉ dùng 3 role POS, không role đính kèm; POS MANAGER tick Allow Modules Stock, Buying, Accounting, MYPOS (`docs/rules/roles.md` §1).
  MYPOS Menu / Menu Item bỏ quyền role `Manager`, `Sales User` (JSON + `PERMS_DROP_ROLES` xóa dòng Custom DocPerm khi migrate); `menu_perm_check` → 38 test.
  Nâng cấp: migrate + clear-cache. Van báo Pass 38/38 (2026-12-06).
- Tồn đọng đã biết: Sales Invoice trả thẳng (CASHIER / MANAGER có create + submit Sales Invoice) chưa chặn (`docs/rules/returns.md` §5); MYPOS Menu tra giá cố định VND (`docs/rules/menu.md` §2); role POS DISPLAY cho TV `/pos/status` (`docs/rules/order_status.md` §6);
  sửa dòng rồi Submit thẳng trên Desk (không Save) có thể bị ERPNext tính CTKM theo dòng (`docs/rules/options.md` §7).

## Sau mỗi thay đổi

1. `python -m py_compile` các file sửa; JSON hợp lệ; frontend: `cd pos && npx tsc --noEmit -p . && npm run build`.
2. Trên bench: `bench --site <site> migrate` nếu đổi DocType / fixtures / workspace / sidebar; khởi động lại bench nếu đổi Python / hooks.
3. `bench --site <site> execute mypos.selfcheck.check_everything.check_everything` → bảng PASS / FAIL / SKIP; dọn dữ liệu thử còn sót:
   `zz_test_shop` (`docs/testing.md` §7). Kiểm tay: `docs/checklist.md`.
4. Thêm quy tắc nghiệp vụ mới → cập nhật `docs/rules/*.md` và selfcheck tương ứng (test cũ lệch quy tắc mới phải sửa cùng lúc).
