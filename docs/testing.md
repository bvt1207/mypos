# Script tự kiểm (`mypos/selfcheck/`)

Script kiểm trên **site thật đã cài app** (không phải unit test). Thư mục tên `selfcheck` (không phải `tests`, file không bắt đầu bằng
`test_`) để `bench run-tests` không tự quét. Chạy được cả khi site **chưa có dữ liệu quán**: test ghi dữ liệu tự dựng "quán thử" tạm.

Quy ước mỗi script:

- Đúng **một hàm** cấp module; hằng số, import và hàm phụ (vd. `retry_deadlock`) đặt trong hàm (dán được vào `bench console`).
- Không đặt tên hàm trùng magic của IPython (`run`, `time`, `load`...).
- Dữ liệu thử có tiền tố `ZZTEST` / `zz.test.*`; dọn trong `finally`: mỗi lần xóa thử lại tối đa 3 lần khi `QueryDeadlockError` (rollback,
  chờ 1 giây), commit ngay; còn sót → in `WARN` + cách xóa tay.
- In từng dòng `PASS` / `FAIL` (vài script cũ dùng `OK`) / `SKIP`, dòng cuối `KẾT QUẢ: ...`.

## 1. Phân loại

| Loại | Script → hàm | Cần dữ liệu quán? |
|---|---|---|
| Điều kiện nền (chỉ đọc) | `prereq_check.check_prereq` | Không |
| **Chỉ đọc** | `apps_screen_check.check_apps_screen` (user có sẵn; thiếu user cho role → SKIP role đó) | Không |
| | `sidebar_check.check_sidebar` (gồm thứ tự Admin, Manager, Cashier, Kitchen) | Không |
| | `workspace_shortcut_check.check_workspace_shortcuts` | Không |
| | `menu_perm_check.check_menu_perms` (2026-12-06: MYPOS Menu / Menu Item không còn quyền Manager / Sales User; 3 role POS + System Manager đủ quyền; chạy sau migrate) | Không |
| **Ghi, chỉ user tạm** | `apps_screen_roles_check.check_apps_screen_roles` (ô MYPOS + điểm đến theo từng role) | Không |
| | `kitchen_desk_check.check_kitchen_desk` (KITCHEN vào Desk, chặn API bán hàng) | Không |
| | `dock_check.check_dock` (0.3.1: Dock "mypos" khớp file, rail + Sidebar MYPOS theo từng role) | Không |
| | `remove_api_key_patch_check.check_remove_api_key_patch` (patch xóa field SePay cũ: sạch sau migrate, chạy lại không lỗi, giả lập site cũ) | Không (tạo / xóa cột tạm trên Branch) |
| **Ghi, quán thử** (tự dựng nếu không truyền tham số) | `branch_profile_check.check_branch_profile` | Quán thử |
| | `walk_in_customer_check.check_walk_in_customer` | Quán thử |
| | `payment_mode_check.check_payment_modes` | 2 quán thử: Mode of Payment theo POS Profile, menu không trùng, khách mặc định |
| | `table_card_check.check_table_card` | Quán thử |
| | `draft_cancel_check.check_draft_cancel` | Quán thử |
| | `open_orders_check.check_open_orders` | Quán thử |
| | `shift_owner_check.check_shift_owner` | Quán thử |
| | `payment_status_check.check_payment_status` | Quán thử |
| | `sepay_hmac_check.check_sepay_hmac` | Quán thử: webhook chỉ nhận chữ ký HMAC hợp lệ (thiếu / sai / lệch giờ / sửa body / phát lại / header `Authorization` → 403; raw body sau make_form_dict) |
| | `customer_display_check.check_customer_display` | Quán thử |
| | `order_status_check.check_order_status` | Quán thử |
| | `poll_load_check.check_poll_load` | Quán thử |
| | `orders_shift_check.check_orders_shift` | Quán thử + ca mở |
| | `legacy_options_check.check_legacy_options` | Quán thử + ca mở |
| | `surcharge_check.check_option_surcharge` | Quán thử + ca mở + CTKM |
| | `order_qr_selftest.run_order_qr_selftest` | Quán thử + ca mở |
| | `order_history_selftest.run_order_history_selftest` (gọi tiếp bộ QR, `run_old=True`) | Quán thử + ca mở |
| | `stock_paid_check.check_stock_paid` (0.3.0: tồn khả dụng sau thanh toán, món tồn + bundle, khớp hàm ERPNext, sổ kho tăng phiên bản) | Quán thử + tồn tạm (`stock_fixture`) |
| | `stock_draft_hold_check.check_stock_draft_hold` (nháp giữ chỗ, hủy trả chỗ) | Quán thử + tồn tạm |
| | `stock_oversell_check.check_stock_oversell` (server chặn vượt tồn, độc lập Stock Settings → Allow Negative Stock, 2 kết nối DB song song cùng bán món cuối) | Quán thử + tồn tạm |
| | `kitchen_flag_check.check_kitchen_flag` (cờ "Gửi pha chế" = 0: không vào bếp, đơn chỉ món này → Sẵn sàng) | Quán thử + user tạm POS KITCHEN |
| | `kitchen_mixed_check.check_kitchen_mixed` (đơn hỗn hợp) | Quán thử |
| | `bundle_capacity_check.check_bundle_capacity` (số ly bundle = min nguyên liệu, theo từng size, "Hết: …") | Quán thử + tồn tạm |
| | `report_access_check.check_report_access` (0.4.0: card Reports, Custom Role, ma trận role × report, Manager A không thấy dữ liệu B ở 5 report + danh sách GL Entry / Sales Invoice / Stock Ledger Entry / Bin, kể cả khi cố lọc sang B) | 2 quán thử + Cost Center / kho / TK / hóa đơn tạm |
| | `pos_shift_report_check.check_pos_shift_report` (0.4.0: POS Shift Report — 2 chi nhánh thử, ca đóng thật + ca mở, hóa đơn nhiều giờ, đơn hủy; số ca / hóa đơn / tiền, biểu đồ theo giờ, lọc, Group By (tổng nhóm = tổng ca), quyền Manager A / B / Cashier / Kitchen, User chỉ Select + ô Cashier theo chi nhánh; 0.5.0: S7 dòng Total, S8 giờ làm — ca qua nửa đêm, ca đang mở, Long / Zero / Overlap, Group By Cashier tổng giờ, `cashier_options`, không cột Link User) | 2 quán thử + ca + phiếu đóng ca tạm |
| | `transaction_discount_check.check_transaction_discount` (2026-12-05: luật giảm trên cả hóa đơn 149k / 150k / 200k, hàng tặng, CTKM theo món, tổng khớp preview / nháp / QR / webhook / tiền mặt, luật tắt / hết hạn, /order, đổi điểm + luật nhiều số điểm, 2 luật) | Quán thử + Loyalty Program tạm |
| | `gift_name_check.check_gift_names` (dòng hàng tặng hiện tên món / "<món gốc> · <size>", tặng đúng biến thể đã mua; preview /pos + /order, màn khách, đơn nháp, chi tiết đơn, Pha chế) | Quán thử + biến thể tạm |
| | `return_order_check.check_return_order` (0.5.0: trả đơn R1–R18 — món không pha chế / pha chế Chưa làm / Đã làm / hỗn hợp / Không thực hiện được, trả một phần nhiều lần 90k = 30k + 60k, hoàn Cash kể cả gốc QR, tồn khả dụng + bundle, chặn Desk / REST / ngữ cảnh khác, quyền: thu ngân trả được trong ca của mình + System Manager trả được + pha chế bị chặn, đơn đã trả vẫn ở "Đã thanh toán", ca (quản lý + thu ngân), tranh chấp tuần tự, request_id lặp, hàng tặng / giảm hóa đơn 3,33% / đổi điểm, chi nhánh (quản lý / thu ngân A không trả được đơn B, thu ngân B trả được), đóng ca thật rồi dọn (ERPNext commit khi gộp): tiền mặt kỳ vọng + chứng từ "Chưa in" không chặn đóng ca + credit note + sổ kho;
R19 tab "Đã trả": mã chứng từ trả về, danh sách chỉ chứng từ trả, thẻ / chi tiết, số đếm, ghi "Đã in" (quyền, chi nhánh), Lịch sử) | 2 quán thử + tồn tạm + user / Loyalty Program tạm |
| | `purchase_access_check.check_purchase_access` (0.5.0: mua hàng P1–P9 — ma trận quyền Custom DocPerm (cancel / amend chỉ PO, không delete), chuỗi PO → PR → PI → Payment Entry của Manager A / B + hook đầu phiếu, chặn kho / Cost Center / tài khoản / Mode of Payment chi nhánh khác, Manager 2 kho thiếu kho đầu phiếu, không thấy / không mở chứng từ mua + Stock Entry chi nhánh khác, cancel + amend PO, Purchase Order Analysis theo chi nhánh, Loyalty Point Entry theo chi nhánh, workspace, System Manager đọc được; WARN: phiếu trống đầu phiếu do Admin tạo / có sẵn trên site) | 2 quán thử + kho / Cost Center / TK / Mode of Payment / NCC / món tạm + user tạm |
| Công cụ | `test_shop.zz_test_shop` (dựng / dọn / liệt kê quán thử), `check_everything.check_everything` (chạy gộp) | — |

Tổng: 1 điều kiện nền + 4 chỉ đọc + 4 ghi không cần quán + 29 ghi quán thử = 38 test (2026-12-06: thêm `menu_perm_check`; 0.2.0: thêm `payment_mode_check`, `sepay_hmac_check`,
`remove_api_key_patch_check`; 0.3.0: thêm 6 test tồn kho / Gửi pha chế; 0.3.1: `desktop_icon_check` → `dock_check`; 2026-12-04: thêm `gift_name_check`; 0.4.0: thêm `report_access_check`, `pos_shift_report_check`;
0.5.0: thêm `return_order_check`, `pos_shift_report_check` kiểm thêm cột Returns; bổ sung: `purchase_access_check`, `pos_shift_report_check` S7 dòng Total).

Tồn tạm (`stock_fixture.zz_stock_fixture`): món `ZZTEST-*-<mã>` quản lý tồn + Bin ở kho của POS Profile thử, ghi thẳng `Bin.actual_qty`
(KHÔNG tạo Stock Entry / sổ kho / bút toán), Product Bundle tạm; dọn Bin + Product Bundle trước khi dọn quán thử. `zz_test_shop("list")`
liệt kê cả Bin / Product Bundle `ZZTEST*` còn sót. `stock_oversell_check` C2 bật tạm Stock Settings → Allow Negative Stock TRONG giao dịch
rồi rollback ngay (không commit); C4 mở 2 kết nối DB bằng thread — không dựng được thì in "CHƯA KIỂM CHỨNG: phần song song" và chạy dự phòng
tuần tự.

## 2. Điều kiện nền và cách tạo

`check_prereq` in từng mục OK / THIẾU (chặn) / CẢNH BÁO (không chặn). Thiếu mục chặn → mọi test "quán thử" **SKIP có lý do**.

| Mục | Chặn? | Cách tạo |
|---|---|---|
| DocType MYPOS *, 3 role POS | Có | `bench --site <site> migrate` |
| Company mặc định | Có | Setup Wizard ERPNext (`/app/setup-wizard`): Country Vietnam, Currency VND |
| Company dùng tiền **VND** | Có | MYPOS Menu tra giá cố định VND (`rules/menu.md` §2) |
| Tài khoản mặc định Company: phải thu, doanh thu, Cost Center, Write Off, Round Off (+ Cost Center), tiền mặt / ngân hàng | Có | Setup Wizard tạo sẵn; thiếu thì Company → tab Accounts |
| Năm tài chính chứa hôm nay | Có | Desk → Fiscal Year → New |
| Kho (Warehouse không phải nhóm) | Có | Setup Wizard tạo "Stores - <abbr>" |
| Mode of Payment loại Cash có tài khoản cho Company | Có | Desk → Mode of Payment → Cash → Accounts |
| Customer Group, Territory (không phải nhóm), Item Group "All Item Groups", UOM "Nos" | Có | Setup Wizard |
| POS Settings → Invoice Type = **POS Invoice** (mặc định ERPNext là "Sales Invoice") | Có | Desk → POS Settings → Invoice Type → Save |
| Redis cache | Có | `bench start` |
| Price List bán | Không | quán thử tự tạo Price List riêng |
| Scheduler | Không | `bench --site <site> enable-scheduler` |
| socket.io (`localhost:<socketio_port>`) | Không | `bench start` (thiếu: màn POS poll, không realtime) |

## 3. Quán thử (`test_shop.zz_test_shop`)

Test ghi dữ liệu gọi KHÔNG tham số → `zz_test_shop("create")` dựng, chạy test trên đó, `zz_test_shop("drop", tag)` dọn trong `finally`.
Truyền tham số (POS Profile / món / Branch có sẵn) → chạy trên dữ liệu đó như trước, không dựng quán thử.

Tag `ZZTEST-<MMDDHHMMSS><3 ký tự>`, gồm: Item Group, Price List (VND), 4 món không tồn kho (`-CF` 30.000, `-TS` 35.000 có Option Group
"Đường" legacy `sugar_level`, `-ESP` 39.000 có Pricing Rule tạm 2–3 ly −5% / ≥ 4 ly −10%, `-FREE` 20.000), Mode of Payment "<tag> Bank",
Customer "<tag> WI" (khách vãng lai), Branch (thương hiệu + SePay giả, API key ngẫu nhiên) + 2 thẻ bàn, POS Profile (Cash + Bank, Applicable for
Users = Administrator), MYPOS Menu; test cần ca: POS Opening Entry của Administrator. Không đụng dữ liệu thật; không đổi cấu hình site.

## 4. Cách chạy

Kết quả in ra terminal (stdout). `bench execute` commit sau khi hàm xong; các script tự dọn trước đó.

```bash
cd ~/frappe-bench
# điều kiện nền
bench --site <site> execute mypos.selfcheck.prereq_check.check_prereq
# chạy gộp (prereq -> chỉ đọc -> ghi user tạm -> ghi quán thử nếu prereq đạt), bảng PASS / FAIL / SKIP cuối
bench --site <site> execute mypos.selfcheck.check_everything.check_everything
bench --site <site> execute mypos.selfcheck.check_everything.check_everything --kwargs "{'include_write': False}"   # chỉ phần đọc
bench --site <site> execute mypos.selfcheck.check_everything.check_everything --kwargs "{'only': ['table_card_check']}"
# từng test (không tham số = quán thử tạm)
bench --site <site> execute mypos.selfcheck.sidebar_check.check_sidebar
bench --site <site> execute mypos.selfcheck.table_card_check.check_table_card
# trên dữ liệu có sẵn
bench --site <site> execute mypos.selfcheck.table_card_check.check_table_card \
  --kwargs "{'pos_profile': 'POS A', 'item_code': 'MA-MON', 'mode_of_payment': 'Cash'}"
```

Trong `bench --site <site> console`:

```python
# Cách 1 — import (khuyến nghị)
from mypos.selfcheck.check_everything import check_everything
rows = check_everything()

from mypos.selfcheck.table_card_check import check_table_card
check_table_card()

# Cách 2 — dán hàm: gõ %cpaste, dán TOÀN BỘ nội dung file (vd. mypos/selfcheck/sidebar_check.py), gõ -- rồi Enter, sau đó gọi:
check_sidebar()
```

Dữ liệu ghi trong console không tự commit; các script tự commit / rollback như khi chạy bằng `bench execute`.

## 5. Kết quả mong đợi

| Test | Site mới, chưa cấu hình (chỉ migrate) | Site đủ điều kiện nền |
|---|---|---|
| `check_prereq` | THIẾU (ít nhất POS Settings Invoice Type; chưa Setup Wizard → Company...) | ĐỦ điều kiện nền |
| `check_apps_screen` | PASS phần hook / Administrator / Guest; SKIP role chưa có user | PASS |
| `check_sidebar` | PASS (gồm thứ tự) | PASS |
| `check_workspace_shortcuts` | PASS | PASS |
| `check_menu_perms` | PASS (sau migrate) | PASS |
| `check_apps_screen_roles` | PASS (user tạm, không cần dữ liệu) | PASS |
| `check_kitchen_desk` | PASS | PASS |
| `check_dock` | PASS (user tạm, không cần dữ liệu) | PASS |
| 23 test quán thử | SKIP: "Thiếu điều kiện nền: ..." | PASS (mục cần SePay / Loyalty có thể in SKIP riêng) |

**Đã chạy trên bench thật (2026-11-27):** frappe / erpnext 16.61.0, một site mới (Setup Wizard Vietnam / VND, POS Settings
Invoice Type = POS Invoice), `check_everything` → **31/31 PASS, 0 SKIP** (2026-11-29, bản 0.3.0; trước 25/25, 23/23, 22/22); quán thử dựng và dọn sạch ở cả 23 test (`zz_test_shop("list")`
cuối log không còn dữ liệu thử). Lỗi quán thử (nếu có) in ở dòng "LỖI dựng quán thử ..." và quán thử tự dọn phần đã tạo.

Lần chạy đó tìm ra 2 lỗi app trên ERPNext 16.61 (đã sửa: tự mở ca thiếu `balance_details` — `rules/roles.md` §2b; CTKM theo tổng qty mất
khi lưu đơn — `rules/options.md` §7) và cập nhật các test viết trước quy tắc D1 (Pha chế theo POS Profile), chặn đóng ca khi còn
Draft / đơn chưa pha chế, 1 profile đang bật / Branch.

## 6. Lỗi thường gặp

| Hiện tượng | Xử lý |
|---|---|
| Mọi test quán thử SKIP "Thiếu điều kiện nền: Company mặc định" | Chạy Setup Wizard (Vietnam / VND), rồi `check_prereq` lại |
| SKIP "POS Settings → Invoice Type = POS Invoice" | Desk → POS Settings → Invoice Type = POS Invoice |
| SKIP "Company dùng tiền VND" | Dùng Company tiền VND (menu tra giá VND) |
| "LỖI dựng quán thử ...: ..." | Đọc thông báo (thường thiếu tài khoản mặc định của Company); sửa rồi chạy lại; quán thử đã tự dọn |
| `QueryDeadlockError` khi dọn | Script tự thử lại 3 lần; còn sót → mục 7 |
| socket.io không chạy | Chỉ cảnh báo; `bench start`; DEV mở site bằng `localhost` (`rules/realtime.md` §6) |
| `check_apps_screen` FAIL "hook ..." ngay sau copy | Khởi động lại bench (`bench start` / `bench restart`) để nạp `hooks.py` mới |
| `check_sidebar` FAIL thứ tự sau migrate | Nạp lại file Sidebar: `bench --site <site> execute frappe.modules.import_file.import_file_by_path --args "['<bench>/apps/mypos/mypos/mypos/sidebar/mypos/mypos.json']" --kwargs "{'force': True}"`, rồi clear-cache |

## 7. Dọn khi test dừng giữa chừng

```bash
# liệt kê dữ liệu thử còn sót (chỉ đọc)
bench --site <site> execute mypos.selfcheck.test_shop.zz_test_shop --kwargs "{'action': 'list'}"
# xóa mọi quán thử ZZTEST-* (đơn, ca, POS Profile gắn Branch thử, món, giá, CTKM, Option Group, khách, Mode of Payment, Branch)
bench --site <site> execute mypos.selfcheck.test_shop.zz_test_shop --kwargs "{'action': 'drop'}"
bench --site <site> execute mypos.selfcheck.test_shop.zz_test_shop --kwargs "{'action': 'drop', 'tag': 'ZZTEST-1127130501ABC'}"
```

Dữ liệu riêng của từng test (POS Profile "ZZTEST <tên test> ...", user `zz.test.*`) bình thường do chính test dọn. Còn sót thì trong
`bench --site <site> console`:

```python
import frappe
for u in frappe.get_all("User", filters={"name": ["like", "zz.test.%"]}, pluck="name"):
    for c in frappe.get_all("Contact", filters={"user": u}, pluck="name"):
        frappe.delete_doc("Contact", c, force=1, ignore_permissions=True)
    frappe.delete_doc("User", u, force=1, ignore_permissions=True)
frappe.db.commit()
print(frappe.get_all("POS Profile", filters={"name": ["like", "ZZTEST%"]}, pluck="name"))   # xóa tay sau khi hủy / xóa đơn của chúng
```
