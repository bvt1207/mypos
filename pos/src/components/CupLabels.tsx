import { createPortal } from "react-dom";
import { customerLabel } from "../lib/format";
import { formatOptions } from "../lib/options";
import type { KitchenOrder, OrderDetail } from "../types";
import { netItems } from "./ReceiptModal";

/** Một ly = một tem. i chạy 1..n trên toàn đơn. */
export interface Cup {
	key: string;
	itemIndex: number;
	name: string;
	size: string;
	/** Chuỗi tùy chọn đã ghép ("Nhóm giá trị · ..."), rỗng nếu món không có tùy chọn. */
	opts: string;
	i: number;
	n: number;
}

export interface LabelJob {
	order: KitchenOrder;
	cups: Cup[];
}

const cupCount = (qty: number) => Math.max(1, Math.round(qty || 0));

/** Số thứ tự ly (1..n) của từng món, chỉ dựa trên qty — dùng để vẽ nút trên thẻ. */
export function cupIndexes(order: KitchenOrder): { per: number[][]; n: number } {
	let next = 1;
	const per = order.items.map((it) => {
		const list: number[] = [];
		for (let k = 0; k < cupCount(it.qty); k += 1) list.push(next++);
		return list;
	});
	return { per, n: next - 1 };
}

/** Trải phẳng món thành danh sách ly; size lấy từ getOrderDetail (ghép theo vị trí món). */
export function buildCups(order: KitchenOrder, detail: OrderDetail | null): Cup[] {
	const { per, n } = cupIndexes(order);
	const cups: Cup[] = [];
	// order.items chỉ gồm món pha chế -> ghép size với các món pha chế của chi tiết đơn (bỏ món lấy tại quầy).
	// Số lượng còn lại sau trả hàng (0.5.0): server cũng bỏ dòng đã trả hết khỏi order.items -> chỉ số dòng khớp nhau.
	const detailItems = netItems(detail?.items || []).filter((d) => d.send_to_kitchen !== 0);
	order.items.forEach((it, idx) => {
		const d = detailItems[idx];
		const size = d && d.item_code === it.item_code ? d.size || "" : "";
		per[idx].forEach((i) => {
			cups.push({
				key: `${order.name}-${i}`,
				itemIndex: idx,
				name: it.item_name,
				size,
				opts: formatOptions(it.options),
				i,
				n,
			});
		});
	});
	return cups;
}

/** Phần tử chỉ hiện khi in (portal ngoài #root). Mỗi tem là một trang. */
export default function CupLabels({ job }: { job: LabelJob | null }) {
	if (!job) return null;
	const { order, cups } = job;
	// Dòng cuối tem (2026-11-24): "Bàn #07 · {tên}" (Tại quán) hoặc "{tên}"; khách vãng lai = "Khách lẻ" (cờ is_walk_in).
	// Một dòng, dài thì "…" (.pos-label__who); mã đơn đầy đủ vẫn ở dòng foot.
	const who = [order.buzzer_number ? `Bàn #${order.buzzer_number}` : "", customerLabel(order)]
		.filter(Boolean)
		.join(" · ");

	return createPortal(
		<div className="pos-print-only">
			{cups.map((c) => (
				<div key={c.key} className="pos-label">
					<div className="pos-label__name">
						{c.name}
						{c.size ? ` (${c.size})` : ""}
					</div>
					{c.opts ? <div className="pos-label__opts">{c.opts}</div> : null}
					{order.order_note ? <div className="pos-label__note">{order.order_note}</div> : null}
					<div className="pos-label__foot">
						<span>{order.name}</span>
						<span>
							{c.i}/{c.n}
						</span>
					</div>
					<div className="pos-label__who">{who}</div>
				</div>
			))}
		</div>,
		document.body
	);
}
