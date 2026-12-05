# Module Rules: Trả đơn (POS Invoice Return) — mypos 0.5.0

> Paths: `mypos/mypos/doctype/pos_invoice_hooks/order_return.py` (quy tắc, dựng chứng từ, chặn đường vòng), `mypos/mypos/api/return_api.py`
> (API), `pos/src/components/ReturnModal.tsx`, `pos/src/pages/Orders.tsx`, `pos/src/components/ReceiptModal.tsx` (phiếu trả hàng).
> Làm 2026-12-05 (quyết định chủ dự án trong plan đã duyệt). Kiểm tra: `mypos/selfcheck/return_order_check.py` (R1–R18).

## 1. Ai, khi nào

- **Thu ngân + quản lý** (đổi 2026-12-05, trong 0.5.0): POS CASHIER, POS MANAGER, System Manager, Administrator — hằng
  `return_api.RETURN_ROLE_KEYS = ("manager", "cashier")` trên `pos_api._pos_roles()`, kiểm ở server (`_require_return_role`) cho cả 3 API.
  POS KITCHEN (không kèm role trên) không thấy nút "Trả đơn" và server trả PermissionError. "MYPOS Admin" là workspace của System Manager, không phải role.
- Đơn thuộc **POS Profile của người thao tác** (cùng `resolve_pos_profile_name` với màn Đơn hàng; người không phải quản lý phải nằm trong
  "Applicable for Users" của profile — `require_membership`). Đơn chi nhánh khác = "Không tìm thấy đơn".
- Mọi chốt khác giữ nguyên cho thu ngân: chỉ ca đang mở của đúng POS Profile, lý do bắt buộc, chỉ hoàn tiền mặt, ghi người / giờ
  (`custom_return_by` / `custom_return_at`), `request_id`, chặn Desk Return / REST / API chuẩn.

| Thao tác | POS CASHIER | POS MANAGER | System Manager / Administrator | POS KITCHEN |
|---|---|---|---|---|
| Thấy nút "Trả đơn", xem dòng trả được (`get_return_options`) | Có (profile mình) | Có (profile mình) | Có | Không |
| Xem tiền hoàn (`preview_return`) | Có | Có | Có | Không |
| Trả đơn (`return_order`) | Có (ca đang mở của profile mình) | Có | Có | Không |
| Tạo chứng từ trả qua Desk / REST / `make_sales_return` | Không | Không | Không | Không |
| Hủy chứng từ trả | Không (không có Cancel) | Không | Chỉ Administrator / role có Cancel chuẩn | Không |

## 1b. Giao diện: tab "Đã trả" + in phiếu trả (chốt 2026-12-05, thay bản "bỏ tab")

- **Luồng:** đơn đủ điều kiện có nút "Trả đơn" (không đủ → nút khóa + lý do `return_block_reason`) → hộp chọn dòng / số lượng (dòng khóa mờ +
  lý do, không vượt số còn trả được) → "Hoàn tiền mặt X" do server tính → lý do bắt buộc → xác nhận → `return_order` trả `return_name` →
  giao diện **tự chuyển sang tab "Đã trả"**, chọn chứng từ vừa tạo, mở phiếu trả **bắt buộc in** → In → "Đã in phiếu trả thành công".
- **Tab "Đã trả" = danh sách CHỨNG TỪ TRẢ** (không phải đơn gốc): `pos_api.get_orders(status="returned")` (ca hiện tại + Lịch sử của quản lý),
  `get_orders_shift.returns` + `get_orders_summary.counts.returned` (số đếm cập nhật cùng poll / realtime như các tab khác). Đơn gốc ở
  "Đã thanh toán" với huy hiệu "Đã trả một phần / Đã trả toàn bộ". Không có bộ lọc phụ.
- Thẻ chứng từ (gọn, 2026-12-05): dòng 1 "Trả cho #<đơn gốc>" + tiền hoàn (âm); dòng 2 số chứng từ + giờ trả. Không nhãn "Hoàn tiền mặt",
  không nhãn in, không tên người (xem ở chi tiết).
- Chi tiết chứng từ: tiêu đề "Phiếu trả #…", dòng phụ giờ trả (MỘT lần) · khách; món đã trả (tên, size, số lượng, thành tiền), tổng hoàn tiền mặt,
  "Trả cho đơn #<mã ngắn>" (bấm → tab "Đã thanh toán", chọn đơn gốc), lý do, người thực hiện, nút In. Không nhãn Đã in / Chưa in (đơn thường cũng
  không có); cờ in vẫn ghi ở server (`custom_receipt_printed`, API vẫn trả `custom_receipt_printed` / `receipt_printed` / `printed`).
- Đơn gốc: mỗi chứng từ trả một dòng "#<chứng từ>  −X  ›", cả dòng bấm được → tab "Đã trả", chọn đúng chứng từ (không nhãn in, không lý do / người).
  Deep link `/pos/orders?ret=<chứng từ>` (giữ khi tải lại trang).
- Bố cục: tiêu đề / dòng phụ / dòng thông tin không tràn khung (giá trị co lại, tên dài cắt "…", lý do dài xuống dòng gọn).

**In phiếu trả = y hệt hóa đơn thường** (đã đọc code 2026-12-05):

| | Hóa đơn thường (sau thanh toán) | Phiếu trả (sau khi trả) |
|---|---|---|
| Mở tự động, bắt buộc | `ReceiptModal forced`: không ×, không Esc / bấm nền | Giống |
| Trước khi bấm In | Không đóng được | Giống |
| Sau khi bấm In (afterprint) | Có "Bỏ qua in" + xác nhận; in xong → "Đã in … thành công" rồi tự đóng | Giống; ghi `custom_receipt_printed` = 1 (+ giờ / người) qua `return_api.mark_return_printed` |
| Cờ "đã in" ở server | **Không có** | **Có** (`custom_receipt_printed` + giờ / người in cuối; từ 2026-12-05 không hiện nhãn trên giao diện, chỉ để đối soát trên Desk / API) |
| In lại | Nút "In" ở chi tiết | Nút "In lại" ở chi tiết; mỗi lần in cập nhật giờ / người in cuối |
| Chặn đóng ca khi chưa in | **Không** | **Không** (giữ đúng quy tắc đơn thường; selfcheck R18 kiểm) |

- Trường hợp biên: [Inference] trình duyệt chỉ báo hộp thoại in đã đóng (`afterprint`), KHÔNG biết giấy có ra máy in không — bấm Hủy trong hộp
  thoại in / máy in lỗi / mất máy in vẫn tính là "Đã in" (đơn thường cũng vậy). Thoát giữa chừng (tải lại / đóng tab / "Bỏ qua in") → chứng từ giữ
  "Chưa in", in lại từ tab "Đã trả". Gọi `mark_return_printed` lỗi mạng → hiện lỗi, chứng từ vẫn "Chưa in", in lại được.
- Đơn được trả khi: đơn bán đã thu tiền (docstatus 1, `is_return` 0, status `Paid` hoặc `Credit Note Issued`), **chưa gộp**, thuộc **ca đang
  mở** của POS Profile (`owner` = thu ngân của ca, giờ ghi sổ ≥ giờ mở ca), POS Profile có Mode of Payment loại **Cash**.
  Ca đã đóng / đơn đã gộp → "xử lý trả hàng ngoài MYPOS (kế toán)". Không có ca mở → chặn.

## 2. Dòng được trả (theo từng dòng)

| Dòng | Điều kiện |
|---|---|
| Không pha chế (`custom_send_to_kitchen = 0`: bánh, chai nước) | Luôn trả được (kể cả đơn đã pha chế / đã hoàn thành) |
| Pha chế (cờ khác 0, kể cả dòng tặng) | Chỉ khi `custom_kitchen_status` của đơn ∈ {**Chưa làm**, **Không thực hiện được**} |

- Không có trạng thái "đang làm": pha chế bấm thẳng Chưa làm → Đã làm. "Đã làm" / "Đã hoàn thành" / "Khách không nhận" → dòng pha chế khóa,
  hiện mờ "Đã pha chế, không thể trả".
- Số lượng ≤ đã mua − đã trả (`returned_qty_map`, gom theo `pos_invoice_item` của chứng từ trả đã submit). Trả nhiều lần được.

## 3. Loại đơn và tiền hoàn

| Loại đơn | Trả một phần | Trả toàn bộ |
|---|---|---|
| Không CTKM / CTKM theo món | Có — giá dòng khách thực trả (đã giảm), không thu lại ưu đãi khi rớt ngưỡng | Có |
| Giảm trên hóa đơn (luật, không đổi điểm) | Có — phân bổ theo tỷ lệ (`net_amount` ERPNext đã phân bổ) | Có |
| Có hàng tặng | **Chặn** (hàng tặng gắn số lượng mua, chưa có cách tính đúng) | Có |
| Có đổi điểm | **Chặn** (ERPNext xóa MỌI Loyalty Point Entry của đơn gốc khi có chứng từ trả → trả một phần sẽ hoàn TOÀN BỘ điểm đổi) | Có — hoàn đủ điểm đổi, điểm tích tính lại = 0 |
| Có phụ phí Actual khác phụ thu topping | **Chặn** | Có |

- Tiền hoàn mỗi dòng = `net_amount` gốc × q / qty gốc (làm tròn đồng) + phụ thu topping (giá lưu trong `options` lúc bán) × q.
- **Lần trả cuối** (hết mọi số lượng) = đã thu (`rounded_total or grand_total`) − đã hoàn → tổng các lần = đúng số đã thu, không lệch 1 đồng.
- Luôn |tổng đã hoàn| ≤ đã thu. Chứng từ trả `disable_rounded_total = 1` (tiền hoàn = grand_total chính xác).
- Hoàn **CHỈ tiền mặt**: một dòng thanh toán âm, Mode of Payment Cash của POS Profile (Default trước), kể cả đơn gốc trả QR / chuyển khoản.
  Không có đường hoàn Bank / QR. Giao diện hiện "Hoàn tiền mặt X" do server tính (`preview_return`) trước khi xác nhận.

## 4. Chứng từ trả

- `make_sales_return` của ERPNext (giữ `pos_invoice_item` nối dòng gốc, `ignore_pricing_rule`), giữ đúng dòng / số lượng chọn, kho = kho dòng gốc
  (không để ERPNext đổi sang `default_warehouse_for_sales_return`), dựng lại phụ thu, `discount_amount` phân bổ, một dòng Cash.
- Xóa trường bị chép từ đơn gốc: `payment_code`, `payment_status`, `transaction_ref`, `sepay_payment_log`, `buzzer`, `custom_kitchen_status`,
  `redeemed_points`, `order_note`.
- Packed Item (Product Bundle): ERPNext dựng lại theo **định mức hiện tại** × số lượng trả khi validate (đã kiểm chạy thật). Đổi định mức sau khi
  bán thì nguyên liệu hoàn theo định mức mới.
- **Owner = thu ngân của ca đang mở** (`customer_order_api._as_user`), để POS Closing Entry gom được (ERPNext gom theo `owner == closing.user`).
  Người trả thật: `custom_return_by`, `custom_return_at`, lý do bắt buộc `custom_return_reason` (≤ 500 ký tự); Comment trên đơn gốc.
- Đơn gốc: `custom_returned_amount`, `custom_return_state` ("Đã trả một phần" / "Đã trả toàn bộ", bộ lọc chuẩn trên Desk). ERPNext đổi
  status đơn gốc sang **Credit Note Issued** (trước khi gộp) — mọi truy vấn mypos dùng `kitchen_status.SOLD_STATUSES = ("Paid", "Credit Note Issued")`.

## 5. Chặn đường vòng

- Hook `validate` + `before_submit` của POS Invoice gọi `order_return.guard_return`: `is_return = 1` mà không nằm trong `return_context` (đặt ở
  `frappe.local`, gắn đúng `return_against`, chỉ code server trong `return_api` đặt được) → PermissionError, **kể cả System Manager / Administrator**.
  Bị chặn: Desk Create > Return, REST `/api/resource/POS Invoice`, `frappe.client.insert`, `make_sales_return` + insert, Data Import.
  `flags` trong JSON bị Frappe bỏ qua (`RESERVED_KEYWORDS`) nên không giả mạo được từ client.
  [Unverified] Server Script (safe_exec) không truy cập được `frappe.local`; code Python chạy trên server (bench console, app khác) vẫn đặt được.
- Desk: `public/js/pos_invoice.js` gỡ nút "Create > Return" (mọi người). Chặn thật ở server.
- Luồng ERPNext chuẩn không bị ảnh hưởng: đóng ca / gộp (Merge Log tạo Sales Invoice trả, cập nhật POS Invoice bằng `db_set` / `set_status`,
  không validate lại) — đã kiểm chạy thật. Hủy chứng từ trả (chỉ ai có quyền Cancel, vd. Administrator) → `refresh_original` tính lại đơn gốc.
- SePay `_find_invoice_by_code` lọc `is_return = 0` (chứng từ trả không bao giờ là đích của webhook).
- **Không thuộc phạm vi (chỉ báo cáo)**: `setup/roles.py` cấp create + submit **Sales Invoice** cho CASHIER và MANAGER. Trả hóa đơn hợp nhất qua
  mapper bị ERPNext chặn ("Cannot create return for consolidated invoice"); [Unverified] insert thẳng Sales Invoice `is_return = 1` qua REST.
  Cancel POS Invoice: không role MYPOS nào có; Accounts Manager / User (nếu gán) và Administrator vẫn có quyền chuẩn.

## 6. Pha chế, thẻ bàn, tranh chấp

- Trả toàn bộ: đơn gốc → `custom_kitchen_status = "Đã trả hàng"` (trạng thái kết thúc mới, nếu chưa kết thúc) + nhả thẻ bàn; rời mọi hàng chờ.
- Trả một phần: Pha chế / TV / hàng chờ thu ngân / "Đơn của tôi" chỉ hiện số lượng còn lại (`order_return.net_items`), dòng đã trả hết ẩn;
  tem ly / phiếu pha chế dùng số còn lại (`ReceiptModal.netItems`). Trả hết món pha chế mà còn món quầy (đang Chưa làm) → "Đã làm".
- Khóa dòng `SELECT … FOR UPDATE` đơn gốc ở `return_order`, `set_kitchen_status`, `resolve_open_order` → bên khóa trước thắng; bên sau đọc trạng
  thái mới: pha chế đã "Đã làm" → trả bị từ chối; đơn đã trả hết món pha chế → "Đã làm" bị từ chối.
  [Unverified] Kiểm song song thật (hai kết nối) chưa tự động hóa; selfcheck kiểm tuần tự (R12), kiểm tay bằng hai trình duyệt.
- Chống gửi lặp: `request_id` (UUID mỗi lần mở hộp) lưu ở `custom_return_request_id`; trong khóa dòng, đã có → trả lại chứng từ cũ.

## 7. Tồn kho, đóng ca, báo cáo

- Tồn khả dụng trên /pos (`stock_availability._pos_reserved_map`, như ERPNext không lọc `is_return`): chứng từ trả âm cùng kho → tăng lại ngay,
  kể cả nguyên liệu Product Bundle (Packed Item). Không phải sửa hàm tính khả dụng.
- Đóng ca: chứng từ trả (owner thu ngân của ca) được gom; tiền mặt kỳ vọng = bán − hoàn (ERPNext cộng dòng thanh toán âm). Gộp: Sales Invoice
  trả (credit note, `return_against` = hóa đơn hợp nhất của đơn gốc), sổ kho nhập lại phần trả.
- POS Shift Report: cột **Returns** (số chứng từ) + **Returns Amount** (âm); Number of Invoices, biểu đồ giờ chỉ hóa đơn bán; Total Amount, Cash
  ròng sau trả; Average = doanh số bán / số hóa đơn bán.
- `/order` (khách QR): đơn trả toàn bộ → stage `refunded` "Đã hoàn tiền"; số tiền = đã trả − đã hoàn; món đã trả không hiện.
