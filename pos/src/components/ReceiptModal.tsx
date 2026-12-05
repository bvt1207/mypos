import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { isQrOrder, typeLabel } from "./OrderTypeChip";
import { formatOptions, lineUnitSurcharge } from "../lib/options";
import { usePos } from "../lib/pos-context";
import { customerLabel, formatStamp, nowStamp } from "../lib/format";
import { printWithPage } from "../lib/print";
import { formatMoney } from "../store/cart";
import type { OrderDetail } from "../types";

export type ReceiptKind = "customer" | "kitchen";

interface Props {
	order: OrderDetail | null;
	/** customer = hóa đơn khách; kitchen = phiếu pha chế tổng (không giá, không thương hiệu). */
	kind?: ReceiptKind;
	/** Bắt buộc in: không có ×/Đóng, không đóng bằng Esc hay bấm nền. */
	forced?: boolean;
	/** Gọi sau mỗi lần in (afterprint). */
	onPrinted?: () => void;
	onClose: () => void;
}

const RECEIPT_PAGE = "80mm auto";
const DONE_MS = 2000;


const itemTitle = (name: string, size?: string) => (size ? `${name} (${size})` : name);

// Món có CTKM: giá gốc (price_list_rate) cao hơn giá bán (rate) do server trả.
type Item = OrderDetail["items"][number];
const itemPromo = (it: Item) => (it.discount_percentage ?? 0) > 0 || (it.price_list_rate ?? 0) > it.rate;
const promoTotal = (items: Item[]) =>
	items.reduce((sum, it) => sum + (itemPromo(it) ? ((it.price_list_rate ?? 0) - it.rate) * it.qty : 0), 0);

/** Số lượng còn lại sau trả hàng; bỏ dòng đã trả hết (phiếu pha chế / tem ly, 0.5.0). */
export const netItems = (items: Item[]): Item[] =>
	items
		.map((it) => {
			const left = it.qty - (it.returned_qty ?? 0);
			return left === it.qty ? it : { ...it, qty: left, amount: it.qty ? (it.amount * left) / it.qty : 0 };
		})
		.filter((it) => it.qty > 0);

/** Chứng từ trả: in số lượng / thành tiền dương. */
const absItems = (items: Item[]): Item[] =>
	items.map((it) => ({ ...it, qty: Math.abs(it.qty), amount: Math.abs(it.amount) }));

export default function ReceiptModal({ order, kind = "customer", forced = false, onPrinted, onClose }: Props) {
	const { config } = usePos();
	const [attempted, setAttempted] = useState(false);
	const [done, setDone] = useState(false);
	const [confirmSkip, setConfirmSkip] = useState(false);

	// Đơn khác -> bắt đầu lại
	useEffect(() => {
		setAttempted(false);
		setDone(false);
		setConfirmSkip(false);
	}, [order?.name]);

	useEffect(() => {
		if (!order || forced) return;
		const handler = (event: KeyboardEvent) => {
			if (event.key === "Escape") onClose();
		};
		window.addEventListener("keydown", handler);
		return () => window.removeEventListener("keydown", handler);
	}, [order, forced, onClose]);

	// In xong (bắt buộc): báo thành công ~2 giây rồi tự đóng
	useEffect(() => {
		if (!done) return;
		const t = window.setTimeout(onClose, DONE_MS);
		return () => window.clearTimeout(t);
	}, [done, onClose]);

	if (!order) return null;

	const brand = config?.brand;
	const isDraft = order.docstatus === 0;
	const isKitchen = kind === "kitchen";
	// Chứng từ trả (0.5.0): "PHIẾU TRẢ HÀNG", số lượng / tiền in dương, dòng "Hoàn tiền mặt".
	const isReturn = !!order.is_return;
	const title = isKitchen ? "PHIẾU PHA CHẾ" : isReturn ? "PHIẾU TRẢ HÀNG" : isDraft ? "HÓA ĐƠN TẠM TÍNH" : "HÓA ĐƠN";
	const heading = isKitchen
		? "In phiếu pha chế"
		: isReturn
			? "In phiếu trả hàng"
			: forced
				? "In hóa đơn cho khách"
				: "In lại hóa đơn";
	const modeLabel = (mode: string) =>
		config?.payment_modes.find((m) => m.name === mode)?.label || mode;
	const paidRows = order.payments.filter((p) => (isReturn ? p.amount < 0 : p.amount > 0));
	// Phiếu pha chế: chỉ số lượng CÒN LẠI sau trả hàng (món đã trả không pha chế).
	const baseItems = isKitchen ? netItems(order.items) : isReturn ? absItems(order.items) : order.items;
	// Phiếu pha chế: chỉ món có cờ "Gửi pha chế"; món lấy tại quầy ghi một dòng cuối. Hóa đơn khách: mọi món.
	const shownItems = isKitchen ? baseItems.filter((it) => it.send_to_kitchen !== 0) : baseItems;
	const counterItems = isKitchen ? baseItems.filter((it) => it.send_to_kitchen === 0) : [];

	const doPrint = () => {
		setAttempted(true);
		setConfirmSkip(false);
		printWithPage(RECEIPT_PAGE, {
			onAfter: () => {
				onPrinted?.();
				if (forced) setDone(true);
			},
		});
	};

	const onBackdrop = () => {
		if (!forced) onClose();
	};

	let actions;
	if (done) {
		actions = (
			<div className="pos-receipt-done pos-no-print" role="status">
				{isReturn ? "Đã in phiếu trả thành công" : "Đã in hóa đơn thành công"}
			</div>
		);
	} else if (confirmSkip) {
		actions = (
			<div className="pos-receipt-skip pos-no-print">
				<p>
					{isReturn
						? "Đã hoàn tiền nhưng chưa in phiếu trả (chứng từ giữ trạng thái \"Chưa in\"). Bỏ qua?"
						: "Đơn đã thanh toán nhưng chưa in hóa đơn. Bỏ qua?"}
				</p>
				<div className="pos-receipt-actions">
					<button type="button" className="pos-btn" onClick={() => setConfirmSkip(false)}>
						Quay lại
					</button>
					<button type="button" className="pos-btn pos-btn--danger" onClick={onClose}>
						Bỏ qua
					</button>
				</div>
			</div>
		);
	} else {
		actions = (
			<div className="pos-receipt-actions pos-no-print">
				{forced ? (
					attempted ? (
						<button type="button" className="pos-btn pos-btn--ghost" onClick={() => setConfirmSkip(true)}>
							Bỏ qua in
						</button>
					) : null
				) : (
					<button type="button" className="pos-btn" onClick={onClose}>
						Đóng
					</button>
				)}
				<button type="button" className="pos-btn pos-btn--primary" onClick={doPrint}>
					In
				</button>
			</div>
		);
	}

	return createPortal(
		<div className="pos-modal-backdrop pos-modal-backdrop--receipt" onClick={onBackdrop}>
			<div
				className="pos-modal pos-modal--receipt"
				role="dialog"
				aria-modal="true"
				onClick={(event) => event.stopPropagation()}
			>
				<div className="pos-modal__header pos-no-print">
					<h3>{heading}</h3>
					{!forced ? (
						<button type="button" className="pos-modal__close" aria-label="Đóng" onClick={onClose}>
							×
						</button>
					) : null}
				</div>

				<div className="pos-modal__body pos-receipt-body">
					<div className={`pos-receipt ${isKitchen ? "pos-receipt--kitchen" : ""}`}>
						{!isKitchen && brand ? (
							<div className="pos-receipt__brand">
								{brand.logo ? (
									<img className="pos-receipt__logo" src={brand.logo} alt={brand.name || "Logo"} />
								) : null}
								{brand.name ? <div className="pos-receipt__brand-name">{brand.name}</div> : null}
								{brand.address ? <div>{brand.address}</div> : null}
								{brand.phone ? <div>ĐT: {brand.phone}</div> : null}
							</div>
						) : null}

						<div className="pos-receipt__title">{title}</div>

						<div className="pos-receipt__row">
							<span>{isReturn ? "Mã phiếu" : "Mã đơn"}</span>
							<strong>{order.name}</strong>
						</div>
						{isReturn && order.return_against ? (
							<div className="pos-receipt__row">
								<span>Trả cho đơn</span>
								<strong>{order.return_against}</strong>
							</div>
						) : null}
						<div className="pos-receipt__row">
							<span>Giờ</span>
							<span>{formatStamp(order.creation)}</span>
						</div>
						{/* Hóa đơn khách: luôn có. Phiếu pha chế (2026-11-24): có, trừ đơn QR (dòng "Kênh: QR · tên" đã có tên). */}
						{!isKitchen || !isQrOrder(order.order_channel) ? (
							<div className="pos-receipt__row">
								<span>Khách</span>
								<span>{customerLabel(order)}</span>
							</div>
						) : null}
						<div className="pos-receipt__row">
							<span>Loại đơn</span>
							<strong>{typeLabel(order.order_type)}</strong>
						</div>
						{isQrOrder(order.order_channel) ? (
							<div className="pos-receipt__row">
								<span>Kênh</span>
								<strong>QR · {order.customer_name}</strong>
							</div>
						) : order.order_type === "Dine In" ? (
							isKitchen ? (
								<div className="pos-receipt__buzzer">Bàn #{order.buzzer_number || "—"}</div>
							) : (
								<div className="pos-receipt__row">
									<span>Thẻ bàn</span>
									<strong>#{order.buzzer_number || "—"}</strong>
								</div>
							)
						) : null}

						<hr className="pos-receipt__sep" />

						{shownItems.map((it, i) => (
							<div key={`${it.item_code}-${i}`} className="pos-receipt__item">
								<div className="pos-receipt__item-name">
									{isKitchen ? `${it.qty}× ` : ""}
									{itemTitle(it.item_name, it.size)}
								</div>
								{/* Phiếu pha chế: chỉ tên tùy chọn; hóa đơn khách: kèm phụ thu "(+10.000)". */}
								{formatOptions(it.options, !isKitchen) ? (
									<div className="pos-receipt__opts">{formatOptions(it.options, !isKitchen)}</div>
								) : null}
								{!isKitchen && itemPromo(it) ? (
									<div className="pos-receipt__opts">
										Giá gốc {formatMoney(it.price_list_rate ?? 0, "")}
										{(it.discount_percentage ?? 0) > 0 ? ` · KM −${it.discount_percentage}%` : " · KM"}
									</div>
								) : null}
								{!isKitchen ? (
									<div className="pos-receipt__row">
										<span>
											{it.qty} × {formatMoney(it.rate + lineUnitSurcharge(it.options), "")}
										</span>
										<span>{formatMoney(it.amount + lineUnitSurcharge(it.options) * it.qty, "")}</span>
									</div>
								) : null}
							</div>
						))}

						{counterItems.length ? (
							<div className="pos-receipt__opts">
								Lấy tại quầy: {counterItems.map((it) => `${it.qty}× ${itemTitle(it.item_name, it.size)}`).join(", ")}
							</div>
						) : null}

						{order.order_note ? (
							<>
								<hr className="pos-receipt__sep" />
								<div className="pos-receipt__note">
									<strong>Ghi chú:</strong> {order.order_note}
								</div>
							</>
						) : null}

						{isReturn ? (
							<>
								<hr className="pos-receipt__sep" />
								{order.return_reason ? (
									<div className="pos-receipt__note">
										<strong>Lý do:</strong> {order.return_reason}
									</div>
								) : null}
								<div className="pos-receipt__row pos-receipt__total">
									<span>Hoàn tiền mặt</span>
									<span>{formatMoney(Math.abs(order.amount), order.currency)}</span>
								</div>
								<div className="pos-receipt__row">
									<span>Hình thức</span>
									<span>{paidRows.map((p) => modeLabel(p.mode_of_payment)).join(", ") || "Tiền mặt"}</span>
								</div>
							</>
						) : null}

						{!isKitchen && !isReturn ? (
							<>
								<hr className="pos-receipt__sep" />
								{promoTotal(order.items) > 0 ? (
									<div className="pos-receipt__row">
										<span>Khuyến mãi</span>
										<span>−{formatMoney(promoTotal(order.items), "")}</span>
									</div>
								) : null}
								{(order.total_surcharge ?? 0) > 0 ? (
									<div className="pos-receipt__row">
										<span>Gồm phụ thu topping</span>
										<span>{formatMoney(order.total_surcharge ?? 0, "")}</span>
									</div>
								) : null}
								{(order.transaction_discount ?? 0) > 0 ? (
									<div className="pos-receipt__row">
										<span>
											Giảm hóa đơn
											{order.transaction_discount_label ? ` (${order.transaction_discount_label})` : ""}
										</span>
										<span>−{formatMoney(order.transaction_discount ?? 0, "")}</span>
									</div>
								) : null}
								{(order.loyalty_discount ?? 0) > 0 ? (
									<div className="pos-receipt__row">
										<span>
											Giảm giá đổi điểm
											{order.redeemed_points ? ` (${order.redeemed_points} điểm)` : ""}
										</span>
										<span>−{formatMoney(order.loyalty_discount ?? 0, "")}</span>
									</div>
								) : null}
								<div className="pos-receipt__row pos-receipt__total">
									<span>Tổng cộng</span>
									<span>{formatMoney(order.amount, order.currency)}</span>
								</div>
								<div className="pos-receipt__row">
									<span>Thanh toán</span>
									<span>
										{isDraft || !paidRows.length
											? "Chưa thanh toán"
											: paidRows.map((p) => modeLabel(p.mode_of_payment)).join(", ")}
									</span>
								</div>
								{(order.returned_amount ?? 0) > 0 ? (
									<div className="pos-receipt__row">
										<span>Đã hoàn tiền ({order.return_state})</span>
										<span>−{formatMoney(order.returned_amount ?? 0, "")}</span>
									</div>
								) : null}
							</>
						) : null}

						<hr className="pos-receipt__sep" />
						<div className="pos-receipt__foot">In lúc {nowStamp()}</div>
					</div>
				</div>

				{actions}
			</div>
		</div>,
		document.body
	);
}
