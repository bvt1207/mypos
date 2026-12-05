# Checklist kiểm tay sau khi cài / cập nhật MYPOS

Làm SAU khi: cài (`install.md` §2), cấu hình tay (`install.md` §3), script đọc-chỉ PASS (`testing.md`).
Mỗi tài khoản dùng một cửa sổ ẩn danh riêng. `<SITE_URL>` = địa chỉ mở site (vd. `http://localhost:8000`).
Ghi PASS / FAIL vào cột cuối; FAIL thì chép thông báo lỗi + mã đơn.

## A. Workspace, Dock, Sidebar theo role

Chi tiết: `deploy.md` §5. User test KHÔNG có role `Workspace Manager`.

| # | Tài khoản | Mong đợi | PASS / FAIL |
|---|---|---|---|
| A1 | Administrator | Ô MYPOS trên màn Apps; rail trái (Dock) có MỘT nút "MYPOS"; sidebar MYPOS 4 mục theo thứ tự Admin, Manager, Cashier, Kitchen, không có mục DocType lẻ; bấm từng mục chuyển được giữa 4 workspace | |
| A2 | POS MANAGER | Rail: nút MYPOS; sidebar chỉ Manager; card Shift & Cash, Order Handling, Menu & Promotions, QR & Display | |
| A3 | POS CASHIER | Rail: nút MYPOS; sidebar chỉ Cashier (Open MYPOS, Customer Display, Order Status, Shift); không thấy Admin / Manager / Kitchen, không thấy MYPOS Menu / Buzzer / Option Group trong sidebar | |
| A4 | POS KITCHEN | Rail: nút MYPOS; sidebar chỉ Kitchen (shortcut Kitchen Screen → `/pos/kitchen`, tab mới); mở `/pos` tự chuyển `/pos/kitchen` | |
| A5 | Mọi tài khoản trên | (i) Mở `/desk` (màn Apps): thấy đúng MỘT ô "MYPOS" (logo app) | |
| A6 | Mọi tài khoản trên | (ii) Bấm ô MYPOS: Administrator / System Manager → `/desk/mypos-admin`, Manager → `/desk/mypos-manager`, Cashier → `/desk/mypos-cashier`, Kitchen → `/desk/mypos-kitchen`, Cashier + Manager → `/desk/mypos-manager`; sidebar MYPOS hiện đúng mục theo role | |
| A7 | User chỉ có role ERPNext (vd. Sales User), không role POS | (iii) Không có ô MYPOS trên màn Apps, không có rail MYPOS, không vào được workspace MYPOS | |

## A2. Báo cáo theo chi nhánh (0.4.0, `docs/rules/reports.md`)

| # | Tài khoản | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|---|
| R1 | Administrator | MYPOS Admin → Reports: mở 6 report | Đủ 6; dữ liệu mọi chi nhánh; Stock Projected Qty là report chuẩn | |
| R2 | Manager chi nhánh X | MYPOS Manager → Reports: mở 6 report | Chỉ dữ liệu chi nhánh X; Stock Projected Qty chọn sẵn kho X | |
| R3 | Manager chi nhánh X | Đổi bộ lọc sang chi nhánh / kho / POS Profile khác; gõ URL report Stock Projected Qty chuẩn | Lỗi quyền hoặc không có dữ liệu của chi nhánh khác | |
| R4 | Manager chi nhánh X | POS Shift Report 7 ngày | Ca của chi nhánh X: số hóa đơn, Cash / Bank, giờ cao điểm khớp màn Orders / phiếu đóng ca | |
| R5 | Cashier, Kitchen | Gõ URL `/app/query-report/POS Shift Report`, `/app/query-report/General Ledger` | Không có quyền | |
| R6 | Manager chi nhánh X | POS Shift Report, lần lượt Group By Shift / Day / Cashier / POS Profile / Branch | Dòng **Total** in đậm cuối bảng; cộng đúng; Average Sale = Sales (before returns) / số hóa đơn; khớp ô tóm tắt | |
| R7 | Manager chi nhánh X | Ô Cashier: chọn thu ngân trong danh sách ("Tên (email)") | Không lỗi quyền; danh sách chỉ thu ngân chi nhánh X; gõ `/app/user/<email>` vẫn bị chặn | |
| R8 | Manager chi nhánh X | Group By Cashier, 7 ngày; đối chiếu tay giờ mở → đóng từng ca (mở POS Opening / Closing Entry) | Hours mỗi thu ngân = tổng (đóng − mở) các ca đã đóng, làm tròn phút; ca đang mở có Check "Open", không cộng; ca > 12 giờ có "Long" chữ đỏ | |

## A3. Mua hàng của Manager (0.5.0, `docs/rules/roles.md` §10)

| # | Tài khoản | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|---|
| P1 | Manager NH | MYPOS Manager → Purchasing → Purchase Order → New: NCC, món, kho dòng = kho NH (không chọn Cost Center) → Save → Submit | Submit được; đầu phiếu tự có Kho + Cost Center NH; dòng hàng Cost Center NH | |
| P2 | Manager NH | PO vừa tạo → Create → Purchase Receipt → Submit → Create → Purchase Invoice → Submit → Create → Payment → Mode of Payment Cash NH → Submit | Cả chuỗi submit được; Payment Entry trả từ TK Cash NH vào Creditors | |
| P3 | Manager NH | Mở Purchase Order Analysis; mở Loyalty Point Entry | Chỉ PO / điểm của NH | |
| P4 | Manager NH | Đổi kho / Cost Center / Mode of Payment sang Lê Lợi; gõ URL một PO / Payment Entry của Lê Lợi | Không chọn được / lỗi quyền | |
| P5 | Manager NH | PO nháp đã submit → Cancel → Amend; thử Cancel Purchase Receipt / Invoice / Payment Entry | PO cancel + amend được; các phiếu khác không có nút Cancel / Delete | |
| P6 | Administrator | MYPOS Admin → Purchasing, Purchase Order Analysis, Loyalty Point Entry | Mở được, thấy mọi chi nhánh | |
| P6b | Manager NH | MYPOS Manager → Menu & Promotions → Loyalty Program → mở một chương trình | Xem được, không có nút Save / New / Delete | |
| P7 | Cashier, Kitchen | Gõ URL `/app/purchase-order`, `/app/loyalty-point-entry`, `/app/query-report/Purchase Order Analysis` | Không có quyền; workspace không có link | |

## B. Bán hàng tại quầy

| # | Khu vực | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|---|
| B1 | Bán món | Cashier mở `/pos`, chọn món có tùy chọn (đường / đá / topping), Mang đi, không chọn khách, Tạo đơn | Tự chuyển Orders, mở sẵn đơn Draft; tổng = tổng ở giỏ (CTKM + phụ thu); khách hiện "Khách lẻ" | |
| B2 | Thanh toán tiền mặt | Orders → thu tiền mặt đơn B1 | Đơn Paid; Desk: `payment_status` = Đã thanh toán, Trạng thái pha chế = Chưa làm | |
| B3 | Kitchen | Tài khoản KITCHEN `/pos/kitchen`: đơn B2 ở tab Chưa làm → "Đã làm" | Đơn rời màn KITCHEN; máy Cashier: toast + chấm đỏ cạnh "Pha chế" (≤ 15 giây) | |
| B4 | Kết thúc đơn | Cashier → Pha chế, tab Đã làm → "Đã hoàn thành" | Đơn sang tab Đã hoàn thành, chấm đỏ giảm | |
| B5 | Thẻ bàn | Tại quán, chọn thẻ số 1, tạo đơn; đơn thứ hai chọn lại thẻ 1 | Đơn 2 bị chặn "Thẻ bàn số … đang giữ cho đơn …"; sau khi đơn 1 Đã hoàn thành (hoặc hủy) thẻ 1 chọn lại được | |
| B6 | Hủy đơn | Orders → Draft → Hủy, lý do "Đặt nhầm" | Đơn Cancelled, `custom_cancel_reason` = "Thủ công: Đặt nhầm"; thẻ bàn (nếu có) trả lại | |
| B7 | Tồn kho (0.3.0) | `/pos`: món quản lý tồn (vd. bánh) hiện số xanh; tạo nháp 1 cái | Số giảm 1 (giữ chỗ); hủy nháp → tăng lại; số 0 → đỏ, thẻ mờ, không thêm được | |
| B8 | Chặn vượt tồn | Giỏ: bấm "+" tới mức tồn; gõ số lớn hơn tồn | "+" tắt ở mức tồn; số gõ tự hạ về mức tồn + toast "chỉ còn N" | |
| B9 | 2 thu ngân, món cuối | Tồn = 1; hai máy cùng giỏ 1 cái, bấm Tạo đơn gần như cùng lúc | Một máy tạo được; máy kia "Không đủ hàng để tạo đơn: … đã hết hàng"; số trên máy kia về 0 | |
| B10 | Gửi pha chế = 0 | Đơn chỉ bánh / nước chai, thu tiền | Không vào màn Pha chế của KITCHEN; `/pos/status` cột Sẵn sàng ngay; thu ngân giao → "Đã hoàn thành" | |
| B11 | Đơn hỗn hợp | Cà phê + bánh, thu tiền | Pha chế chỉ thấy cà phê + dòng "Lấy tại quầy: bánh"; tem ly chỉ cà phê | |

## C. Thanh toán chuyển khoản + SePay giả lập

Cần Branch: `sepay_enabled`, `sepay_va_account`, `sepay_bank_code`, `sepay_webhook_secret` (Secret HMAC, `rules/sepay.md` §1).

| # | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|
| C1 | Tạo đơn Draft → "QR" ở Orders | Hiện VietQR; `payment_status` = Đang chờ; thẻ "Chờ QR"; Desk: đọc `payment_code`, `rounded_total` (hoặc `grand_total`) | |
| C2 | Gửi webhook giả (lệnh dưới) | Trả `success: true`; đơn Paid, `payment_status` = Đã thanh toán, Chưa làm | |
| C3 | Gửi lại đúng lệnh `curl` của C2 (cùng TS + SIG) | HTTP 403, Error Log "SePay webhook: chữ ký đã dùng (phát lại)"; chạy lại CẢ khối (TS mới) → `already_processed: true`, đơn không đổi | |
| C4 | Ký bằng secret sai / bỏ 2 header / TS lệch > 300 giây | HTTP 403, Error Log "SePay webhook: chữ ký sai" / "thiếu chữ ký HMAC" / "timestamp quá hạn" | |

```bash
# Ký như SePay (HMAC-SHA256 trên "{timestamp}.{raw_body}"). Chạy lại cả khối để có timestamp + chữ ký mới.
SECRET='<sepay_webhook_secret của Branch>'
BODY='{"content":"<payment_code>","transferAmount":<số tiền>,"id":"TEST-0001","transferType":"in","gateway":"TEST"}'
TS=$(date +%s)
SIG="sha256=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')"
curl -s -X POST "<SITE_URL>/api/method/mypos.mypos.doctype.sepay.sepay.sepay_webhook" \
  -H "Content-Type: application/json" -H "X-SePay-Timestamp: $TS" -H "X-SePay-Signature: $SIG" --data-binary "$BODY"
```

Gửi body bằng `--data-binary` đúng chuỗi đã ký (không định dạng lại JSON).

## D. Web đặt món QR `/order/<token>`

Cần: một ca đang mở của POS Profile chi nhánh; `MYPOS Order QR` của Branch; `host_name` đúng (`deploy.md` §3).

| # | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|
| D1 | Mở `order_url` của MYPOS Order QR (cửa sổ ẩn danh / điện thoại) | Logo + tên quán từ Branch, banner MYPOS Banner (nếu có) | |
| D2 | Đăng nhập SĐT + tên, chọn món, giỏ, Đặt món | Màn thanh toán: VietQR + đếm ngược 15 phút | |
| D3 | Webhook giả như C2 với `payment_code` của đơn QR | Điện thoại: đã thanh toán → "Đơn của tôi" Đang chuẩn bị; Orders / Kitchen có chip "QR" | |
| D4 | Kitchen "Đã làm" đơn QR | Điện thoại: banner "mời đến quầy nhận" + rung / bíp; Cashier KHÔNG nhận toast cho đơn QR | |
| D5 | Không có ca mở → mở lại `/order/<token>` | "Quán chưa mở bán" | |

## E. Màn hiển thị

| # | Khu vực | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|---|
| E1 | Customer Display | Cùng tài khoản Cashier, tab / máy khác mở `/pos/customer`; thêm món ở `/pos` | Màn khách hiện món + tổng (server tính); giỏ rỗng → banner | |
| E2 | Customer Display | Sinh QR cho đơn → thanh toán (tiền mặt hoặc C2) | Hiện VietQR → "Thanh toán thành công" (phải thu 0) → về banner | |
| E3 | `/pos/status` | Tài khoản TV (POS KITCHEN riêng) mở `/pos/status` | Cột trái Chưa làm, cột phải Đã làm; chỉ mã ngắn + tên rút gọn + món, không SĐT / tiền | |
| E4 | `/pos/status` | Đổi trạng thái ở màn Pha chế | TV đổi ≤ 1 giây (chấm xanh, socket) / ≤ 5 giây (chấm vàng) | |

## E2. Trả đơn (0.5.0, `docs/rules/returns.md`)

| # | Tài khoản | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|---|
| R1 | Cashier chi nhánh (trong ca của mình) | Đơn đã thu 90.000 (3 món không pha chế) → "Trả đơn" → chọn 1 món, lý do → xác nhận | "Hoàn tiền mặt 30.000"; tự sang tab "Đã trả", chọn chứng từ vừa tạo, phiếu trả bắt buộc in → In → "Đã in phiếu trả thành công"; đơn gốc ở "Đã thanh toán" có huy hiệu "Đã trả một phần". Thẻ tab "Đã trả" chỉ 2 dòng: "Trả cho #…" + tiền hoàn; số chứng từ + giờ (không nhãn Hoàn tiền mặt / Đã in / Chưa in / tên người) | |
| R1b | Cashier | Ở đơn gốc bấm dòng chứng từ "#… −X ›"; F5 trang | Sang tab "Đã trả", chọn đúng chứng từ; sau F5 vẫn mở đúng (`?ret=`); chi tiết chứng từ: giờ chỉ một lần, "Trả cho đơn #…" (mã ngắn, bấm về đơn gốc), lý do, người thực hiện, nút In; không có nhãn Đã in / Chưa in; không tràn khung ở máy tính tiền (≥ 1280px) và tablet (1024 / 768px) | |
| R1c | Cashier | Trả đơn rồi bấm In → "Bỏ qua in" (hoặc tải lại trang trước khi in) → đóng ca | In lại từ chi tiết chứng từ được ("Đã in phiếu trả thành công"); đóng ca KHÔNG bị chặn (như hóa đơn thường) | |
| R2 | Manager | Trả nốt 2 món | Tổng hoàn 90.000, "Đã trả toàn bộ", nút "Trả đơn" biến mất kèm lý do | |
| R3 | Manager | Đơn có món pha chế "Chưa làm" → trả một món | Màn Pha chế / TV chỉ còn món chưa trả; trả hết → đơn rời màn Pha chế | |
| R4 | Kitchen + Manager | Pha chế bấm "Đã làm" → Manager mở "Trả đơn" | Dòng pha chế mờ "Đã pha chế, không thể trả"; dòng không pha chế vẫn trả được | |
| R5 | Manager | Đơn gốc trả QR → trả đơn | Chứng từ trả chỉ một dòng tiền mặt âm | |
| R6 | Kitchen; Cashier chi nhánh khác | Kitchen mở `/pos` (chỉ Pha chế); Cashier A gọi trả đơn của chi nhánh B | Kitchen không có nút "Trả đơn"; Cashier A bị từ chối "Không tìm thấy đơn" | |
| R7 | System Manager | Desk → POS Invoice đã submit → menu Create | Không có "Return"; tạo POS Invoice trả qua REST / import → lỗi "Chứng từ trả hàng chỉ được tạo từ màn Đơn hàng…" | |
| R8 | Manager | Đóng ca có chứng từ trả | Tiền mặt kỳ vọng = bán − hoàn; POS Shift Report: Returns / Returns Amount, Total ròng | |

## F. Đóng ca

| # | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|
| F1 | Còn Draft hoặc đơn Paid Chưa làm / Đã làm → POS Closing Entry, Submit | Bị chặn, liệt kê mã đơn theo nhóm | |
| F2 | Xử lý hết (hủy / Đã hoàn thành / "Xử lý đơn" trên Desk) → đóng ca lại | Submit được; POS Invoice của ca thành Consolidated, có Sales Invoice gộp | |
| F3 | Cashier B đóng ca của Cashier A | Bị chặn; POS MANAGER đóng thay được (comment "Đóng ca thay") | |

## G. Job nền

| # | Thao tác | Mong đợi | PASS / FAIL |
|---|---|---|---|
| G1 | `bench --site <site> scheduler status` | enabled (nếu không: `bench --site <site> enable-scheduler`) | |
| G2 | Đơn QR Draft không thanh toán, chờ > 20 phút | Tự Cancelled, lý do "Tự động (QR hết hạn): …" | |
