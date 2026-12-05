import frappe
from frappe import _
import hashlib
import hmac
import secrets
import time
from datetime import datetime
import json as _json
from contextlib import contextmanager
from frappe.utils import flt

# Xác thực webhook SePay bằng HMAC-SHA256 (2026-11-28, docs/rules/sepay.md §1). SePay gửi:
#   X-SePay-Timestamp: <unix giây lúc ký>
#   X-SePay-Signature: sha256=<hex HMAC-SHA256(secret, "{timestamp}." + raw_body)>
# Secret: Branch.sepay_webhook_secret (Password) của chi nhánh của đơn.
SIGNATURE_HEADER = "X-SePay-Signature"
TIMESTAMP_HEADER = "X-SePay-Timestamp"
SIGNATURE_TOLERANCE_SECONDS = 300
# Chống phát lại: chữ ký đã xử lý thành công được nhớ trong Redis (đặt sau commit; rollback -> không nhớ, SePay gửi lại được).
REPLAY_CACHE_PREFIX = "mypos_sepay_sig:"
REPLAY_TTL_SECONDS = 2 * SIGNATURE_TOLERANCE_SECONDS

# Import helper functions from branch_config module
from ..branch_config.branch_config import (
    get_va_bank_config,
    get_sepay_qr_url,
)
from ..pos_invoice_hooks.pos_invoice_hooks import PAYMENT_CANCELLED, PAYMENT_PAID, PAYMENT_WAITING

@frappe.whitelist()
def generate_qr_for_invoice(invoice_name):
    """Generate VietQR dynamic code for a POS Invoice.

    This method creates a unique payment_code and VietQR URL for the invoice.
    The invoice status remains Draft until payment is confirmed via webhook.

    Args:
        invoice_name (str): Name of the POS Invoice document.

    Returns:
        dict: Dictionary containing invoice details and payment info:
            - invoice_name: The invoice document name
            - payment_code: Unique payment reference code
            - qr_url: VietQR image URL for display
            - amount: Invoice grand total amount
            - payment_status: "Đang chờ" (chờ chuyển khoản)

    Logic:
        1. Validates invoice exists and doesn't already have a payment_code
        2. Retrieves VA account and bank code from Branch (fallback to Settings)
        3. Generates unique payment_code using invoice name + timestamp + hash
        4. Builds VietQR URL using the VietQR API format
        5. Saves payment_code and status to the invoice
        6. Returns all information for frontend display
    """
    try:
        invoice = frappe.get_doc("POS Invoice", invoice_name)

        # Check if invoice already has a payment_code (idempotent)
        if invoice.payment_code:
            return {
                "invoice_name": invoice_name,
                "payment_code": invoice.payment_code,
                "qr_url": _get_existing_qr_url(invoice.payment_code, invoice),
                "amount": invoice.rounded_total or invoice.grand_total,
                "payment_status": invoice.payment_status or PAYMENT_WAITING,
                "idempotent": True,
            }

        # Get VA and bank config for this invoice's branch
        va_config = get_va_bank_config(invoice_name)
        va_account = va_config.get("va_account", "")
        bank_code = va_config.get("bank_code", "")

        # Generate unique payment code
        # Format: POS-{invoice_name}-{YYYYMMDD}-{hash}
        timestamp = datetime.now().strftime("%Y%m%d")
        unique_hash = secrets.token_hex(3).upper()
        payment_code = f"POS-{invoice_name}-{timestamp}-{unique_hash}"

        # Build VietQR URL
        qr_url = get_sepay_qr_url(va_account, bank_code, invoice.rounded_total or invoice.grand_total, payment_code)

        # 2026-11-28: dòng thanh toán = mode chuyển khoản (Bank) của POS Profile của đơn (không giữ mode lúc tạo đơn,
        # không lấy mode ngoài profile; profile thiếu mode Bank -> lỗi rõ).
        _set_bank_mode(invoice)

        # Update invoice with payment info (status still Draft)
        invoice.payment_code = payment_code
        invoice.payment_status = PAYMENT_WAITING  # 2026-11-25: trước ghi "Chưa thanh toán" (lệch với Orders / Desk)
        # transaction_ref cleared for new payment
        if invoice.transaction_ref:
            invoice.transaction_ref = ""
        # Clear payment log for new payment
        invoice.sepay_payment_log = ""

        # Invoice đã tồn tại → chỉ save, không insert lại
        invoice.save(ignore_permissions=True)

        return {
            "invoice_name": invoice_name,
            "payment_code": payment_code,
            "qr_url": qr_url,
            "amount": invoice.rounded_total or invoice.grand_total,
            "payment_status": PAYMENT_WAITING,
            "idempotent": False,
        }

    except Exception as e:
        frappe.log_error(
            title="SePay Generate QR Error",
            message=f"{str(e)}\n{frappe.get_traceback()}",
        )
        frappe.throw(_("Lỗi khi tạo mã QR thanh toán: {0}").format(str(e)))


def _set_bank_mode(invoice):
    """Đặt dòng thanh toán của đơn = mode Bank đầu tiên trong bảng Payments của POS Profile (thứ tự dòng, white-label)."""
    from ...api.pos_api import set_invoice_payment_mode

    if not invoice.pos_profile:
        frappe.throw(_("Đơn {0} không có POS Profile.").format(invoice.name))
    return set_invoice_payment_mode(invoice, frappe.get_doc("POS Profile", invoice.pos_profile), "Bank")


def _get_existing_qr_url(payment_code, invoice):
    """Get existing QR URL for an invoice that already has a payment_code.

    Args:
        payment_code (str): Payment code of the invoice
        invoice (doc): POS Invoice document

    Returns:
        str: VietQR URL
    """
    # Get VA and bank config for this invoice's branch
    va_config = get_va_bank_config(invoice.name)
    va_account = va_config.get("va_account", "")
    bank_code = va_config.get("bank_code", "")

    return get_sepay_qr_url(va_account, bank_code, invoice.rounded_total or invoice.grand_total, payment_code)


@frappe.whitelist(allow_guest=True)
def sepay_webhook():
    """Receive SePay webhook and update POS Invoice payment."""

    try:
        # 0. Có đủ header chữ ký + timestamp còn hạn + chưa xử lý (chống phát lại) — TRƯỚC khi đọc DB.
        signed = _check_signature_headers()

        # 1. Đọc JSON theo format SePay
        payload = frappe.request.get_json(silent=True) or {}

        if not payload:
            frappe.throw(_("Không có dữ liệu JSON từ SePay"))

        content = str(
            payload.get("content") or payload.get("code") or ""
        ).strip()

        amount = flt(payload.get("transferAmount") or 0)

        transaction_id = str(
            payload.get("id") or payload.get("referenceCode") or ""
        ).strip()

        transfer_type = str(
            payload.get("transferType") or ""
        ).strip().lower()

        if not content:
            frappe.throw(_("SePay không gửi mã nội dung chuyển khoản"))

        if amount <= 0:
            frappe.throw(_("Số tiền chuyển khoản không hợp lệ"))

        # Chỉ nhận giao dịch chuyển tiền vào
        if transfer_type and transfer_type != "in":
            return {
                "success": False,
                "message": "Không phải giao dịch chuyển tiền vào",
            }

        # 2. Chuẩn hóa mã để bỏ qua dấu gạch ngang, khoảng trắng
        def normalize_code(value):
            return "".join(
                char
                for char in str(value or "").upper()
                if char.isalnum()
            )

        normalized_content = normalize_code(content)

        # 3. Tìm POS Invoice theo payment_code (Draft HOẶC đã submit, để retry của SePay
        #    nhận được phản hồi idempotent). Không quét toàn bảng: xem _find_invoice_by_code.
        matched_invoice = _find_invoice_by_code(content, normalized_content)

        if not matched_invoice:
            frappe.log_error(
                title="SePay POS Invoice Not Found",
                message=(
                    f"content={content}\n"
                    f"normalized_content={normalized_content}"
                ),
            )
            frappe.throw(
                _("Không tìm thấy POS Invoice có payment_code khớp với nội dung SePay")
            )

        invoice = frappe.get_doc(
            "POS Invoice", matched_invoice.name
        )

        # 3b. Xác thực webhook đến từ SePay (chữ ký HMAC bằng secret của Branch của đơn).
        #     Mọi nhánh bên dưới (kể cả phản hồi idempotent) chỉ chạy SAU bước này.
        _verify_sepay_signature(invoice, signed)

        # 3a. Đơn đã hủy (docstatus 2: hủy tay / job hết hạn) mà tiền vẫn về -> đánh dấu trên chính đơn,
        #     báo quản lý; không thanh toán lại đơn. Idempotent theo transaction_id (custom_late_payment_ref).
        if invoice.docstatus == 2:
            return _record_late_payment(invoice, payload, transaction_id, amount)

        # 3b'. Đơn đã submit: KHÔNG BAO GIỜ xác nhận lại.
        #      already_processed CHỈ khi: docstatus = 1 VÀ payment_status = "Đã thanh toán"
        #      VÀ transaction_ref = transaction_id của webhook (SePay gửi lại đúng giao dịch).
        if invoice.docstatus == 1:
            if (
                invoice.payment_status == PAYMENT_PAID
                and transaction_id
                and (invoice.transaction_ref or "") == transaction_id
            ):
                return {
                    "success": True,
                    "message": "Giao dịch đã được xử lý trước đó",
                    "invoice_name": invoice.name,
                    "already_processed": True,
                }
            # Đơn đã submit nhưng giao dịch khác (khách chuyển 2 lần, hoặc đơn đã thu tiền mặt):
            # ghi log để đối soát/hoàn tiền thủ công. Trả success để SePay không retry mãi;
            # không trả dữ liệu đơn/khách, không xác nhận lại.
            frappe.log_error(
                title="SePay: giao dịch cho đơn đã submit, cần đối soát",
                message=(
                    f"invoice={invoice.name}\n"
                    f"payment_status={invoice.payment_status}\n"
                    f"transaction_ref_da_luu={invoice.transaction_ref}\n"
                    f"transaction_id_moi={transaction_id}\n"
                    f"amount={amount}\ncontent={content}\n"
                    f"gateway={payload.get('gateway')}\n"
                    f"transactionDate={payload.get('transactionDate')}"
                ),
            )
            return {
                "success": True,
                "needs_review": True,
                "message": "Mã thanh toán đã được sử dụng; giao dịch được ghi nhận để đối soát.",
            }

        # 3c. Đơn Draft: LUÔN đi tiếp (khớp số tiền, ghi thanh toán, submit). Không có nhánh
        #     already_processed nào cho Draft. transaction_id đã có trên đơn khác chỉ ghi cảnh báo
        #     (id do SePay cấp; trùng thường do test thủ công dùng lại id) — không chặn thanh toán.
        if transaction_id and frappe.db.exists(
            "POS Invoice",
            {"transaction_ref": transaction_id, "docstatus": 1, "name": ["!=", invoice.name]},
        ):
            frappe.log_error(
                title="SePay: transaction_id đã có trên đơn khác",
                message=f"invoice={invoice.name}\ntransaction_id={transaction_id}\ncontent={content}",
            )

        if invoice.payment_status == PAYMENT_CANCELLED:
            frappe.throw(_("Giao dịch thuộc POS Invoice đã bị hủy"))

        if invoice.docstatus != 0:
            frappe.throw(_("POS Invoice không còn ở trạng thái Draft"))

        # 5. Kiểm tra số tiền
        expected_amount = flt(
            invoice.rounded_total or invoice.grand_total
        )

        if abs(amount - expected_amount) > 0.01:
            frappe.log_error(
                title="SePay POS Amount Mismatch",
                message=(
                    f"Invoice={invoice.name}\n"
                    f"Expected={expected_amount}\n"
                    f"Received={amount}"
                ),
            )
            frappe.throw(
                _("Số tiền không khớp. Cần {0}, nhận được {1}").format(
                    expected_amount, amount
                )
            )

        # 6. Mode of Payment = mode chuyển khoản (Bank) của POS Profile của đơn (2026-11-28; trước đây giữ mode gán lúc
        #    tạo đơn — có thể là mode ngoài profile). Profile thiếu mode Bank -> lỗi rõ (ghi Error Log bên dưới).
        mode_of_payment = _set_bank_mode(invoice)["name"]
        invoice.payments[0].amount = expected_amount

        # 7. Cập nhật thông tin giao dịch SePay. payment_status = "Đã thanh toán" do hook before_submit ghi
        #    (pos_invoice_hooks.py, 2026-11-25) — một nơi cho mọi đường thanh toán.
        invoice.transaction_ref = transaction_id

        log_entry = {
            "content": content,
            "transaction_id": transaction_id,
            "referenceCode": payload.get("referenceCode"),
            "transferAmount": amount,
            "gateway": payload.get("gateway"),
            "transactionDate": payload.get("transactionDate"),
            "received_at": frappe.utils.now_datetime().strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
        }

        existing_log = []

        if invoice.sepay_payment_log:
            try:
                existing_log = _json.loads(
                    invoice.sepay_payment_log
                )
                if not isinstance(existing_log, list):
                    existing_log = [existing_log]
            except (ValueError, TypeError):
                existing_log = []

        existing_log.append(log_entry)

        invoice.sepay_payment_log = _json.dumps(
            existing_log[-50:],
            ensure_ascii=False,
        )

        # 7b. Thiếu tồn khi submit (Q4, 2026-11-29): tiền đã về nhưng ERPNext sẽ từ chối submit vì tồn bị trừ ngoài POS
        #     sau khi đơn giữ chỗ. Không submit, giữ đơn Draft, ghi nhận để quản lý xử lý; trả success để SePay không gửi lại.
        from ..pos_invoice_hooks.stock_availability import submit_shortfall

        missing = submit_shortfall(invoice)
        if missing:
            return _record_stock_blocked_payment(invoice, payload, transaction_id, amount, missing)

        # 8. Lưu và submit POS Invoice.
        # Webhook là allow_guest (user Guest). save/submit của ERPNext gọi
        # get_party_account -> account_perm_check, không bị ignore_permissions bỏ qua.
        # Vì vậy CHỈ bước này (đã qua xác thực chữ ký HMAC, khớp đơn, khớp số tiền) chạy dưới
        # user hệ thống; hook on_submit (kitchen status, buzzer, Loyalty Point Entry,
        # đổi điểm) chạy trong cùng phạm vi. Không cấp quyền Account cho Guest/role nào.
        with _as_system_user():
            invoice.save(ignore_permissions=True)
            invoice.submit()
        invoice.reload()

        return {
            "success": True,
            "message": "Xác nhận thanh toán SePay thành công",
            "invoice_name": invoice.name,
            "payment_code": invoice.payment_code,
            "transaction_id": transaction_id,
            "amount": amount,
            "mode_of_payment": mode_of_payment,
            "invoice_status": invoice.status,
            "docstatus": invoice.docstatus,
            "payment_status": invoice.payment_status,
        }

    except frappe.PermissionError:
        # Sai / thiếu chữ ký, hết hạn, phát lại: trả 403 nguyên trạng, không bọc thành lỗi chung.
        raise

    except Exception as e:
        frappe.log_error(
            title="SePay POS Webhook Error",
            message=f"{str(e)}\n{frappe.get_traceback()}",
        )
        frappe.throw(
            _("Lỗi xử lý webhook SePay: {0}").format(str(e))
        )


def _record_late_payment(invoice, payload, transaction_id, amount):
    """Tiền về cho đơn ĐÃ HỦY (docstatus 2). Gọi SAU _verify_sepay_signature.

    Ghi trên chính đơn: custom_late_payment = 1, nối transaction_id vào custom_late_payment_ref, nối giao dịch vào
    sepay_payment_log (giữ dữ liệu giao dịch); Comment + Error Log; Notification Log cho quản lý của POS Profile
    (không có ai -> mọi POS MANAGER). Không thanh toán lại / không mở lại đơn.
    Idempotent: transaction_id đã có trong custom_late_payment_ref -> trả cùng phản hồi, không ghi thêm.
    Không có transaction_id -> không chống trùng được, mỗi lần gọi đều ghi.
    """
    from ..pos_invoice_hooks.kitchen_status import notify_profile_managers

    message = "Đơn {0} đã hủy trước khi nhận tiền; giao dịch được ghi nhận để đối soát.".format(invoice.name)
    response = {"success": True, "needs_review": True, "message": message}

    # Khóa dòng: SePay gửi lại song song không ghi trùng.
    row = frappe.db.sql(
        "SELECT `custom_late_payment_ref`, `sepay_payment_log` FROM `tabPOS Invoice` WHERE `name` = %s FOR UPDATE",
        (invoice.name,),
        as_dict=True,
    )[0]
    refs = [r for r in (row.custom_late_payment_ref or "").split(",") if r.strip()]
    if transaction_id and transaction_id in refs:
        return response

    received_at = frappe.utils.now_datetime().strftime("%Y-%m-%d %H:%M:%S")
    entry = {
        "late_payment": True,
        "content": payload.get("content") or payload.get("code"),
        "transaction_id": transaction_id,
        "referenceCode": payload.get("referenceCode"),
        "transferAmount": amount,
        "gateway": payload.get("gateway"),
        "transactionDate": payload.get("transactionDate"),
        "received_at": received_at,
    }
    try:
        log = _json.loads(row.sepay_payment_log or "[]")
        if not isinstance(log, list):
            log = [log]
    except (ValueError, TypeError):
        log = []
    log.append(entry)

    if transaction_id:
        refs.append(transaction_id)
    frappe.db.set_value(
        "POS Invoice",
        invoice.name,
        {
            "custom_late_payment": 1,
            "custom_late_payment_ref": ",".join(refs)[:140],
            "sepay_payment_log": _json.dumps(log[-50:], ensure_ascii=False),
        },
        update_modified=True,
    )
    amount_text = frappe.format_value(flt(amount), {"fieldtype": "Currency"})
    frappe.get_doc(
        {
            "doctype": "Comment",
            "comment_type": "Info",
            "reference_doctype": "POS Invoice",
            "reference_name": invoice.name,
            "content": _("Tiền về sau khi hủy: mã giao dịch {0}, số tiền {1}, giờ giao dịch {2}, nhận lúc {3}. Cần đối soát / hoàn tiền.").format(
                transaction_id or "(không có)", amount_text, payload.get("transactionDate") or "", received_at
            ),
        }
    ).insert(ignore_permissions=True)
    frappe.log_error(
        title="SePay: tiền về sau khi đơn đã hủy",
        message=f"invoice={invoice.name}\ntransaction={transaction_id}\namount={amount}\npayload={_json.dumps(payload, ensure_ascii=False, default=str)[:4000]}",
    )
    notify_profile_managers(
        invoice.pos_profile,
        _("Tiền chuyển khoản {0} đến sau khi đơn {1} đã hủy — cần đối soát.").format(amount_text, invoice.name),
        "POS Invoice",
        invoice.name,
        fallback_all=True,
    )
    return response


def _record_stock_blocked_payment(invoice, payload, transaction_id, amount, missing):
    """Tiền về cho đơn Draft nhưng không đủ tồn để submit (Q4). Gọi SAU xác thực chữ ký + khớp số tiền.

    Đơn giữ Draft (không thanh toán). Ghi giao dịch vào sepay_payment_log (đánh dấu stock_blocked), Comment, Error Log,
    Notification Log cho quản lý của POS Profile (không có ai -> mọi POS MANAGER). Idempotent theo transaction_id.
    Quản lý: nhập / điều chỉnh kho rồi submit đơn trên Desk (mode chuyển khoản), hoặc hủy đơn + hoàn tiền.
    """
    from ..pos_invoice_hooks.kitchen_status import notify_profile_managers

    message = "Đơn {0} chưa đủ hàng để xác nhận; giao dịch được ghi nhận để đối soát.".format(invoice.name)
    response = {"success": True, "needs_review": True, "message": message}

    row = frappe.db.sql(
        "SELECT `sepay_payment_log` FROM `tabPOS Invoice` WHERE `name` = %s FOR UPDATE",
        (invoice.name,),
        as_dict=True,
    )[0]
    try:
        log = _json.loads(row.sepay_payment_log or "[]")
        if not isinstance(log, list):
            log = [log]
    except (ValueError, TypeError):
        log = []
    if transaction_id and any(
        isinstance(e, dict) and e.get("stock_blocked") and e.get("transaction_id") == transaction_id for e in log
    ):
        return response

    received_at = frappe.utils.now_datetime().strftime("%Y-%m-%d %H:%M:%S")
    log.append(
        {
            "stock_blocked": True,
            "missing": missing,
            "content": payload.get("content") or payload.get("code"),
            "transaction_id": transaction_id,
            "referenceCode": payload.get("referenceCode"),
            "transferAmount": amount,
            "gateway": payload.get("gateway"),
            "transactionDate": payload.get("transactionDate"),
            "received_at": received_at,
        }
    )
    frappe.db.set_value(
        "POS Invoice",
        invoice.name,
        {"sepay_payment_log": _json.dumps(log[-50:], ensure_ascii=False)},
        update_modified=True,
    )
    amount_text = frappe.format_value(flt(amount), {"fieldtype": "Currency"})
    missing_text = ", ".join(missing)
    frappe.get_doc(
        {
            "doctype": "Comment",
            "comment_type": "Info",
            "reference_doctype": "POS Invoice",
            "reference_name": invoice.name,
            "content": _("Tiền về nhưng không đủ hàng để xác nhận đơn (thiếu: {0}): mã giao dịch {1}, số tiền {2}, nhận lúc {3}. "
                "Nhập / điều chỉnh kho rồi submit đơn, hoặc hủy + hoàn tiền.").format(
                missing_text, transaction_id or "(không có)", amount_text, received_at
            ),
        }
    ).insert(ignore_permissions=True)
    frappe.log_error(
        title="SePay: tiền về nhưng thiếu tồn để submit",
        message=f"invoice={invoice.name}\nmissing={missing_text}\ntransaction={transaction_id}\namount={amount}",
    )
    notify_profile_managers(
        invoice.pos_profile,
        _("Đơn {0}: đã nhận {1} nhưng thiếu hàng ({2}) — cần xử lý.").format(invoice.name, amount_text, missing_text),
        "POS Invoice",
        invoice.name,
        fallback_all=True,
    )
    from ..pos_invoice_hooks.change_feed import bump

    bump(invoice.pos_profile)
    return response


# Ký tự bỏ đi khi chuẩn hóa payment_code ở SQL (mã sinh ra chỉ gồm chữ, số, "-").
_CODE_STRIP_CHARS = ("-", " ", ".", "/", "_")
# Giới hạn quét của đường dự phòng (nội dung chuyển khoản bị ngân hàng bỏ dấu "-").
_FALLBACK_LOOKUP_DAYS = 30
_LOOKUP_FIELDS = ["name", "docstatus", "creation"]


def _find_invoice_by_code(content, normalized_content):
    """POS Invoice (docstatus 0, 1 hoặc 2 — đơn đã hủy vẫn tìm được để ghi tiền về sau) có payment_code khớp nội dung chuyển khoản.

    1. Khớp chính xác `payment_code = content` -> dùng index của cột payment_code.
    2. Dự phòng (ngân hàng bỏ "-", đổi hoa/thường): so mã đã chuẩn hóa bằng SQL, chỉ
       trong các đơn tạo trong _FALLBACK_LOOKUP_DAYS ngày gần nhất, LIMIT 2.
    Có >= 2 đơn khớp ở bước 2 -> log, không đoán (trả None).
    """
    if not normalized_content:
        return None

    exact = frappe.get_all(
        "POS Invoice",
        # is_return = 0: chứng từ trả hàng không bao giờ là đích của webhook (2026-12-05, docs/rules/returns.md).
        filters={"payment_code": content.strip(), "docstatus": ["in", [0, 1, 2]], "is_return": 0},
        fields=_LOOKUP_FIELDS,
        order_by="creation desc",
        limit=1,
    )
    if exact:
        return exact[0]

    expr = "UPPER(`payment_code`)"
    for ch in _CODE_STRIP_CHARS:
        expr = f"REPLACE({expr}, '{ch}', '')"
    since = frappe.utils.add_days(frappe.utils.now_datetime(), -_FALLBACK_LOOKUP_DAYS)
    rows = frappe.db.sql(
        f"""
        SELECT `name`, `docstatus`, `creation`
        FROM `tabPOS Invoice`
        WHERE `docstatus` IN (0, 1, 2)
          AND IFNULL(`is_return`, 0) = 0
          AND `creation` >= %(since)s
          AND IFNULL(`payment_code`, '') != ''
          AND {expr} = %(code)s
        ORDER BY `creation` DESC
        LIMIT 2
        """,
        {"since": since, "code": normalized_content},
        as_dict=True,
    )
    if len(rows) > 1:
        frappe.log_error(
            title="SePay: nhiều POS Invoice khớp cùng mã",
            message=f"normalized_content={normalized_content}\ninvoices={[r.name for r in rows]}",
        )
        return None
    return rows[0] if rows else None


@contextmanager
def _as_system_user():
    """Tạm chạy dưới Administrator trong phạm vi hẹp, luôn trả lại user cũ (Guest với webhook).

    Chỉ dùng SAU khi webhook đã được xác thực (_verify_sepay_signature) và đã khớp đơn + số tiền.
    """
    prev = frappe.session.user
    frappe.set_user("Administrator")
    try:
        yield
    finally:
        frappe.set_user(prev)


def sepay_signature(secret, timestamp, raw_body):
    """Chữ ký SePay: "sha256=" + hex HMAC-SHA256(secret, "{timestamp}." + raw_body). Dùng chung cho webhook và selfcheck."""
    if isinstance(raw_body, str):
        raw_body = raw_body.encode("utf-8")
    message = str(timestamp).encode("utf-8") + b"." + (raw_body or b"")
    return "sha256=" + hmac.new(str(secret).encode("utf-8"), message, hashlib.sha256).hexdigest()


def _replay_key(signature):
    return REPLAY_CACHE_PREFIX + hashlib.sha256(signature.encode("utf-8")).hexdigest()


def _reject_webhook(title, detail=""):
    """403 + Error Log đúng lý do. Không lộ lý do cho bên gọi (thông báo chung)."""
    frappe.log_error(
        title=title,
        message=f"{detail}\nip={getattr(frappe.local, 'request_ip', None)}".strip(),
    )
    raise frappe.PermissionError(_("Webhook SePay không hợp lệ."))


def _check_signature_headers():
    """Bước đầu của webhook, TRƯỚC khi đọc DB: đủ 2 header, timestamp là số nguyên lệch tối đa
    SIGNATURE_TOLERANCE_SECONDS so với giờ server, chữ ký chưa từng xử lý thành công (chống phát lại).
    Trả {signature, timestamp} (timestamp giữ nguyên chuỗi header để ký lại đúng từng ký tự)."""
    signature = str(frappe.get_request_header(SIGNATURE_HEADER) or "").strip().lower()
    timestamp = str(frappe.get_request_header(TIMESTAMP_HEADER) or "").strip()
    if not signature or not timestamp:
        _reject_webhook(
            "SePay webhook: thiếu chữ ký HMAC",
            f"has_signature={bool(signature)}\nhas_timestamp={bool(timestamp)}",
        )
    try:
        ts = int(timestamp)
    except ValueError:
        _reject_webhook("SePay webhook: timestamp không hợp lệ", f"timestamp={timestamp[:40]}")
    skew = int(time.time()) - ts
    if abs(skew) > SIGNATURE_TOLERANCE_SECONDS:
        _reject_webhook("SePay webhook: timestamp quá hạn", f"timestamp={ts}\nskew_seconds={skew}")
    if frappe.cache.get_value(_replay_key(signature)):
        _reject_webhook("SePay webhook: chữ ký đã dùng (phát lại)", f"timestamp={ts}")
    return frappe._dict(signature=signature, timestamp=timestamp)


def _remember_signature(signature):
    """Nhớ chữ ký SAU commit (rollback xóa hàng đợi after_commit -> SePay gửi lại được khi lần đầu lỗi)."""
    key = _replay_key(signature)

    def _set():
        frappe.cache.set_value(key, 1, expires_in_sec=REPLAY_TTL_SECONDS)

    hooks = getattr(frappe.db, "after_commit", None)
    if hooks is not None and hasattr(hooks, "add"):
        hooks.add(_set)
    else:
        _set()


def _verify_sepay_signature(invoice, signed):
    """Chặn webhook giả: chữ ký phải khớp HMAC bằng Branch.sepay_webhook_secret của chi nhánh của đơn,
    tính trên RAW body (frappe.request.get_data(), cùng bytes SePay đã ký).

    Luôn 403 khi không xác thực được; Error Log ghi ĐÚNG lý do: đơn không có POS Profile, POS Profile thiếu Branch,
    Branch chưa cấu hình secret webhook, chữ ký sai.
    """
    from frappe.utils.password import get_decrypted_password

    profile = invoice.get("pos_profile")
    branch_name = frappe.db.get_value("POS Profile", profile, "branch") if profile else None
    secret = (
        get_decrypted_password("Branch", branch_name, "sepay_webhook_secret", raise_exception=False)
        if branch_name
        else None
    )
    detail = f"invoice={invoice.name}\npos_profile={profile}\nbranch={branch_name}"
    if not profile:
        _reject_webhook("SePay webhook: đơn không có POS Profile", detail)
    if not branch_name:
        _reject_webhook("SePay webhook: POS Profile thiếu Branch", detail)
    if not secret:
        _reject_webhook("SePay webhook: Branch chưa cấu hình secret webhook", detail)
    expected = sepay_signature(secret, signed.timestamp, frappe.request.get_data())
    if not hmac.compare_digest(expected.encode("utf-8"), signed.signature.encode("utf-8")):
        _reject_webhook("SePay webhook: chữ ký sai", detail)
    _remember_signature(signed.signature)


def update_sepay_payment_log(invoice_name, log_entry):
    """Append a new log entry to the invoice's sepay_payment_log field.

    Args:
        invoice_name (str): Name of the POS Invoice.
        log_entry (str): JSON string to append.
    """
    invoice = frappe.get_doc("POS Invoice", invoice_name)

    # Get existing log
    existing_log = invoice.sepay_payment_log or "[]"

    try:
        log_list = _json.loads(existing_log)
    except _json.JSONDecodeError:
        log_list = []

    # Append new entry
    try:
        log_entry_dict = _json.loads(log_entry)
        log_list.append(log_entry_dict)
    except _json.JSONDecodeError:
        log_list.append({"log_entry": log_entry})

    # Keep only last 50 entries to avoid field size issues
    if len(log_list) > 50:
        log_list = log_list[-50:]

    # Save back
    invoice.sepay_payment_log = _json.dumps(log_list, ensure_ascii=False, indent=2)
    invoice.save(ignore_permissions=True)


