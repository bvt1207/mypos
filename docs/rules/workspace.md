# Module Rules: Workspace / Sidebar / Dock — MYPOS

> Paths: `mypos/mypos/workspace/` (4 workspace), `mypos/mypos/sidebar/mypos/mypos.json` (Sidebar "MYPOS"),
> `mypos/dock/mypos/mypos.json` (Dock "mypos", từ 0.3.1; Desktop Icon đã bỏ). Không dùng fixture cho Workspace: file JSON chuẩn của module (`standard: 1`)
> được Frappe nạp khi install / migrate.

## 1. Phiên bản Frappe

App yêu cầu Frappe ≥ 16.50 (`pyproject.toml` → `[tool.bench.frappe-dependencies]`). Bench thử: frappe / erpnext 16.61.0.

## 2. Bốn workspace theo vai trò

Module `MYPOS`, mỗi file `mypos/mypos/workspace/<scrub(name)>/<scrub(name)>.json`
(`standard: 1`, `public: 1`, `app: mypos`). Route Desk = `/desk/<slug(name)>`.

| Workspace → route | `roles` | Shortcuts | Cards (Card Break → link) |
|---|---|---|---|
| MYPOS Cashier → `/desk/mypos-cashier` | POS CASHIER, System Manager | Open MYPOS (`/pos`), Customer Display (`/pos/customer`), Order Status (`/pos/status`) | Shift: POS Opening Entry, POS Closing Entry |
| MYPOS Kitchen → `/desk/mypos-kitchen` | POS KITCHEN, System Manager | Kitchen Screen (`/pos/kitchen`), Order Status (`/pos/status`) | — |
| MYPOS Manager → `/desk/mypos-manager` | POS MANAGER, System Manager | Open MYPOS, Order Status | Shift & Cash (Opening, Closing, POS Invoice Merge Log); Order Handling (POS Invoice, MYPOS Buzzer); Menu & Promotions (MYPOS Menu, MYPOS Option Group, Pricing Rule, Promotional Scheme); QR & Display (MYPOS Order QR, MYPOS Banner); Purchasing (0.5.0: Purchase Order, Purchase Receipt, Purchase Invoice, Payment Entry, Supplier); Reports (0.4.0: POS Shift Report, POS Register, Stock Ledger, Stock Projected Qty → report bọc `Branch Stock Projected Qty`, General Ledger, Gross Profit; 0.5.0: + Purchase Order Analysis). 0.5.0: Menu & Promotions thêm Loyalty Program (chỉ xem, 2026-12-05) + Loyalty Point Entry |
| MYPOS Admin → `/desk/mypos-admin` | System Manager | Open MYPOS, Kitchen Screen, Customer Display, Order Status | Branch Setup (Branch, POS Profile, Customer, User Permission); Shift & Cash; Order Handling; Menu & Promotions (+ Loyalty Program); QR & Display; Troubleshooting (Error Log, Notification Log); Purchasing (0.5.0, như Manager); Reports (0.4.0: POS Shift Report + 5 report CHUẨN, Stock Projected Qty là bản chuẩn; 0.5.0: + Purchase Order Analysis). 0.5.0: Menu & Promotions thêm Loyalty Point Entry |

Số dòng sau migrate: Workspace Link Cashier 3 / Kitchen 0 / Manager 31 / Admin 39 (2026-12-05: + Loyalty Program ở Manager; 0.5.0: + card Purchasing 6 dòng, Loyalty Point Entry, Purchase Order Analysis; trước 22 / 31; 0.4.0: nhãn link Report có thể khác tên report — `label` vs `link_to`; + card Reports, link_type Report, is_query_report 1;
trước 15 / 24; quyền mở report: `reports.md`); Workspace Shortcut 3 / 2 / 2 / 4 (2026-11-26: bỏ Draft Orders, Unserved Orders ở Manager / Admin;
2026-11-27: thêm "Order Status" ở cả 4, bỏ tiền tố "MYPOS" ở nhãn shortcut — chỉ "Open MYPOS" giữ nguyên); Has Role 2 / 2 / 2 / 1.

- **Quy tắc hiển thị (đã đọc mã Frappe v16.49 / v16.61):** workspace hiện khi module hiển thị với user (Read ít nhất 1 DocType module,
  roles.md §4) VÀ user có một role trong `roles`. Mọi workspace giới hạn role đều kèm `System Manager` (Administrator có mọi role).
  User có role `Workspace Manager` thấy MỌI workspace (không dùng user đó để test). Link DocType trong card ẩn khi thiếu quyền Read
  (Pricing Rule / Promotional Scheme hiện cho POS MANAGER nhờ quyền trong `PERMS`, không cần role đính kèm). Loyalty Program: từ 2026-12-05 có ở cả Manager (chỉ xem,
  POS MANAGER S R) và Admin — thay quyết định D4 cũ "chỉ Admin".
- **Shortcut màn hình:** "Order Status" → `/pos/status` (màn theo dõi đơn treo TV, `order_status.md`) đứng cuối nhóm shortcut
  ở mọi workspace MYPOS. Nhãn shortcut không lặp tiền tố "MYPOS" (đã nằm trong workspace MYPOS; nhãn dài bị Desk cắt chữ): "Kitchen Screen",
  "Customer Display", "Order Status"; "Open MYPOS" giữ nguyên. Kiểm: `mypos/selfcheck/workspace_shortcut_check.py` (`check_workspace_shortcuts()`, chỉ đọc).
- **Shortcut URL** luôn mở tab mới (`shortcut_widget.js`). **Shortcut DocType** luôn đếm `frappe.db.count` theo `stats_filter` và
  dùng nó làm bộ lọc danh sách (`frappe.route_options`). Hiện không còn shortcut DocType nào (Draft Orders / Unserved Orders đã bỏ
  2026-11-26, chủ dự án quyết định; xem đơn qua card Order Handling → POS Invoice + bộ lọc chuẩn).
- **Mô tả card**: `Workspace Link.description` (Card Break), có ở v16.49 và v16.50+.
- **Sidebar Desk — DocType `Sidebar` theo module** (Frappe 16.61, schema + mã nguồn đã đối chiếu trên bench mới):
  - File: `mypos/mypos/sidebar/mypos/mypos.json` = `<module path>/sidebar/<scrub(title)>/<scrub(title)>.json`
    (`convert_fixtures.export_path`). `bench migrate` nạp file này qua `IMPORTABLE_DOCTYPES` (quét từng module của app).
  - Định dạng giống `convert_fixtures.write_export`: `"doctype": "Sidebar"`, `name` = `title` = **"MYPOS"** (Sidebar đặt tên theo
    `title`, trùng tên module), `module` "MYPOS", `header_icon` "milestone", `app` "mypos", `standard` 1, `items` = các `Sidebar Item`
    (`parentfield` items, `parenttype` Sidebar, `idx`) chỉ gồm trường có giá trị; `json.dumps(indent=1, sort_keys=True)` + xuống dòng cuối.
    Không có `for_user`, `merged_from`, `creation` / `modified`.
  - 4 mục (thứ tự = thứ tự hiển thị), `type` Link, `link_type` Workspace (mục Workspace tự lọc theo `roles` của workspace):

    | idx | label | link_to | icon |
    |---|---|---|---|
    | 1 | Admin | MYPOS Admin | settings |
    | 2 | Manager | MYPOS Manager | chart |
    | 3 | Cashier | MYPOS Cashier | receipt |
    | 4 | Kitchen | MYPOS Kitchen | computer |

    Thứ tự Admin, Manager, Cashier, Kitchen (quyết định chủ dự án 2026-11-27) quyết định điểm đến của ô MYPOS trên màn Apps (mục đầu tiên
    user được xem, xem dưới). Kiểm thứ tự: `sidebar_check`.

  - Mục có `route_options` (trừ Page / URL) phải chuyển thành `filters` (`sidebar.options_as_filters`); 4 mục hiện tại không có.
  - **Không còn** `workspace_sidebar/` (Workspace Sidebar cấp app: bản 16.61 đã bỏ nạp) và **không còn mẹo "sidebar rỗng trùng tên
    module"** của bản cũ: sidebar chính đã tên "MYPOS" = tên module.
  - Mục tiêu: sidebar MYPOS chỉ có 4 mục workspace (thấy theo role), không có mục DocType lẻ (MYPOS Option Group / Order QR / Menu).
    Kiểm: `mypos.selfcheck.sidebar_check.check_sidebar` + kiểm tay 4 tài khoản (`deploy.md` §5). Dự phòng khi 16.61 vẫn sinh mục thừa
    hoặc không nạp Sidebar: `deploy.md` §5.2.
- **Dock "mypos" (rail trái của Desk, từ 0.3.1)** — đã đọc mã Frappe 16.61 trên bench (`frappe/desk/doctype/dock/dock.py`, `boot.py`,
  `model/sync.py`, `public/js/frappe/ui/sidebar/sidebar.js`):
  - File `mypos/dock/mypos/mypos.json` ở **gốc package** (`<app>/dock/<app>/<app>.json`, không nằm trong module): `doctype` Dock, `name` =
    `app` = "mypos", `standard` 1, `user` "", không `mount_on`, MỘT dòng `{link_type: Sidebar, link_to: MYPOS, title: MYPOS,
    icon: storefront-soft}` (icon có sẵn trong bộ icon của ERPNext; Dock standard bắt buộc dòng có icon + title, `dock.py` `validate_added_rows`).
  - Nạp: `sync_for` duyệt `APP_ROOTED_DOCTYPES = [dock, sidebar]` ở gốc app (`sync.py`) khi migrate và install-app (`installer.py` gọi
    `sync_for`); `Dock.validate_app_content` cho phép ghi khi có cờ in_install / in_migrate / in_import. Xóa file → migrate xóa record
    standard mồ côi (`remove_orphan_entities`, "Dock": standard 1).
  - App không ship Dock thì không có rail (header hiện bộ chuyển thay rail) — đó là lý do trước 0.3.1 MYPOS không có trên rail.
  - **Lọc:** cả dock của app bị bỏ (`app_data.dock = []`) khi `has_app_permission()` = False. Dòng `Sidebar` chỉ lọc "module bị chặn"
    (`dock.is_reachable` → `utils/modules.is_module_visible`), **không lọc role**; dòng `Workspace` lọc theo `Workspace.roles`; dòng `URL`
    không lọc gì. Vì vậy chọn phương án A (quyết định chủ dự án 2026-11-30): một dòng Sidebar, phân quyền nằm ở 4 mục Workspace của Sidebar.
  - Bấm nút rail → `module_landing_route("MYPOS")` = mục đầu tiên của Sidebar đã lọc quyền (cùng điểm đến với ô trên màn Apps).
  - Site / user có thể tự xếp dock (Manage Dock, record `standard` 0) — chỉ đè thứ tự / ẩn hiện, không bị migrate xóa.
  - Kiểm: `mypos.selfcheck.dock_check.check_dock` (user tạm từng role).
- **Mục DocType trong Sidebar — KHÔNG thêm** (quyết định 2026-11-30): mục DocType chỉ lọc theo quyền Read (`desk/utils.py::is_item_allowed`),
  không theo role; POS CASHIER và POS KITCHEN có Read trên MYPOS Menu / MYPOS Buzzer / MYPOS Option Group (`roles.md` §2) nên sẽ thấy.
  Các DocType này (và Branch) ở card của workspace MYPOS Manager / MYPOS Admin (lọc bằng `Workspace.roles`). Mục URL cũng không lọc
  (`is_item_allowed` trả True cho url) → không đưa `/pos` vào Sidebar / Dock; dùng shortcut trong workspace theo role.
- **Desktop Icon — đã bỏ (0.3.1):** chỉ nạp khi Desktop Settings → Desktop Page = "Desktop Icons" (`desktop_icon.py::import_desktop_icon_fixtures`,
  mặc định "Apps"), Frappe đang loại bỏ chế độ này (`frappe/desk/RETIRING.md`). Đã xóa `mypos/desktop_icon/` + `desktop_icon_check`.
  Site từng bật lưới icon: migrate tự xóa Desktop Icon standard của app có file đã mất (`sync.py::remove_orphan_entities`, `APP_LEVEL_ENTITIES`)
  → không cần patch. local.com (2026-11-30): 0 dòng Desktop Icon.
- **Ô MYPOS trên màn Apps (chế độ mặc định, cách hiển thị chính)** — ĐÃ TEST PASS 2026-11-27 (`apps_screen_check`, `apps_screen_roles_check`,
  `sidebar_check`) — hook `add_to_apps_screen` trong `mypos/hooks.py`:
  `name` "mypos", `title` "MYPOS", `logo` `/assets/mypos/images/logo.svg` (file `mypos/public/images/logo.svg`),
  `has_permission` `mypos.permissions.has_app_permission` (True khi user có POS CASHIER / POS KITCHEN / POS MANAGER / System Manager,
  hoặc là Administrator; Guest → False). **Không khai `route`** (đã đối chiếu mã Frappe 16.61):
  - `frappe.apps.get_apps` / `frappe.boot.get_app_data` chỉ chép `route` tĩnh của hook (một giá trị cho mọi user).
  - Màn Apps (`desk/page/desktop/desktop.js`) tính điểm đến bằng `sidebar.app_landing_route(app)`: route ngoài `/desk` → mở route đó;
    không có → mục Dock đầu tiên có route `/desk` (dòng Sidebar "MYPOS") → `module_landing_route("MYPOS")` = mục đầu tiên của Sidebar
    "MYPOS" **đã lọc theo quyền** (`resolve_sidebar` → `filter_sidebar_items` → `is_item_allowed`).
  - Lọc mục Workspace (đã đọc mã 16.61): `frappe/desk/utils.py::is_item_allowed` → mục Workspace hiện khi tên nằm trong
    `allowed_workspaces` = `get_workspaces()` → `Workspace.is_permitted`: module MYPOS hiển thị với user VÀ (workspace không có `roles`
    hoặc user có một role của workspace). User có role `Workspace Manager` thấy mọi workspace (đừng dùng để test).
  - Kết quả với Sidebar Admin, Manager, Cashier, Kitchen (roles workspace: Admin = System Manager; Manager = POS MANAGER + System Manager;
    Cashier = POS CASHIER + System Manager; Kitchen = POS KITCHEN + System Manager):

    | User | Mục Sidebar thấy | Bấm ô MYPOS → |
    |---|---|---|
    | System Manager / Administrator | Admin, Manager, Cashier, Kitchen | `/desk/mypos-admin` |
    | Chỉ POS MANAGER | Manager (Admin chỉ System Manager → ẩn) | `/desk/mypos-manager` |
    | Chỉ POS CASHIER | Cashier | `/desk/mypos-cashier` |
    | Chỉ POS KITCHEN | Kitchen | `/desk/mypos-kitchen` |
    | POS CASHIER + POS MANAGER | Manager, Cashier | `/desk/mypos-manager` (mục đầu sau lọc) |
    | Không role POS / Guest | — | không có ô MYPOS |
  - Ô chỉ hiện khi `has_permission` đúng (`on_apps_screen`); app không có setup wizard nên không bị lọc theo setup wizard.
  - Kiểm: `apps_screen_check.check_apps_screen` (chỉ đọc, user có sẵn) và `apps_screen_roles_check.check_apps_screen_roles`
    (user tạm từng role, đúng bảng trên).

## 3. Quy tắc khi sửa JSON workspace

- `link_count` của Card Break = số dòng `type: Link` ngay sau nó.
- `card_name` / `shortcut_name` trong `content` phải khớp chính xác `label` của Card Break / shortcut.
- Mỗi lần sửa phải **tăng `modified`**, nếu không migrate bỏ qua file. Không đổi `creation`, `name`.
- **Workspace Link trùng:** [đã đọc mã v16.61] import file xóa doc cũ cùng mọi dòng con rồi insert lại, nên import không tự sinh dòng trùng.
  Nếu thấy lệch so với bảng số dòng ở §2: xóa tay rồi migrate để nạp lại:
  `for n in ["MYPOS Cashier","MYPOS Kitchen","MYPOS Manager","MYPOS Admin"]: frappe.db.delete("Workspace Link", {"parent": n, "parenttype": "Workspace"})`
  → `frappe.db.commit()`; sau migrate kiểm bằng `mypos.selfcheck.workspace_shortcut_check.check_workspace_shortcuts`.
- Tùy chỉnh workspace trên Desk (Custom Workspace) có thể đè roles / nội dung file.
- Không hardcode thương hiệu quán trong workspace: tên chung "MYPOS", thương hiệu lấy từ Branch.
