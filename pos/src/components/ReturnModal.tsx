import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { shortOrderNo } from "../lib/format";
import { formatOptions } from "../lib/options";
import { formatMoney } from "../store/cart";
import type { ReturnOptions, ReturnResult } from "../types";

const PREVIEW_DEBOUNCE_MS = 300;

function newRequestId(): string {
	if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
	return `${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 14)}`;
}

/**
 * Hộp "Trả đơn" (thu ngân + quản lý, mypos 0.5.0, docs/rules/returns.md). Server là nguồn quyết định: dòng nào trả được, số lượng tối đa,
 * số tiền hoàn (preview_return), và kiểm lại toàn bộ khi xác nhận. Chỉ hoàn tiền mặt.
 * request_id sinh MỘT lần khi mở hộp: bấm lặp / gửi lại chỉ tạo một chứng từ trả.
 */
export default function ReturnModal({
	invoiceName,
	onDone,
	onClose,
}: {
	invoiceName: string;
	onDone: (result: ReturnResult) => void;
	onClose: () => void;
}) {
	const [opts, setOpts] = useState<ReturnOptions | null>(null);
	const [loadError, setLoadError] = useState("");
	const [qty, setQty] = useState<Record<string, number>>({});
	const [reason, setReason] = useState("");
	const [refund, setRefund] = useState<number | null>(null);
	const [previewing, setPreviewing] = useState(false);
	const [previewError, setPreviewError] = useState("");
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState("");
	const requestId = useRef(newRequestId());

	useEffect(() => {
		let alive = true;
		api
			.getReturnOptions(invoiceName)
			.then((o) => {
				if (!alive) return;
				setOpts(o);
				// Chỉ trả toàn bộ: chọn sẵn mọi dòng còn lại (không sửa được).
				if (o.mode === "full_only") {
					setQty(Object.fromEntries(o.lines.filter((l) => l.remaining_qty > 0).map((l) => [l.row, l.remaining_qty])));
				}
			})
			.catch((err: Error) => alive && setLoadError(err.message));
		return () => {
			alive = false;
		};
	}, [invoiceName]);

	const fullOnly = opts?.mode === "full_only";
	const selection = useMemo(
		() =>
			Object.entries(qty)
				.filter(([, q]) => q > 0)
				.map(([row, q]) => ({ row, qty: q })),
		[qty]
	);
	const selectionKey = JSON.stringify(selection);

	// Số tiền hoàn do SERVER tính cho lựa chọn hiện tại (debounce, bỏ kết quả cũ).
	useEffect(() => {
		if (!opts || opts.mode === "blocked" || !selection.length) {
			setRefund(null);
			setPreviewError("");
			return;
		}
		const ctrl = new AbortController();
		setPreviewing(true);
		const t = window.setTimeout(async () => {
			try {
				const p = await api.previewReturn(invoiceName, JSON.parse(selectionKey), ctrl.signal);
				if (ctrl.signal.aborted) return;
				setRefund(p.refund);
				setPreviewError("");
			} catch (err) {
				if (ctrl.signal.aborted) return;
				setRefund(null);
				setPreviewError((err as Error).message);
			} finally {
				if (!ctrl.signal.aborted) setPreviewing(false);
			}
		}, PREVIEW_DEBOUNCE_MS);
		return () => {
			window.clearTimeout(t);
			ctrl.abort();
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [selectionKey, opts, invoiceName]);

	const change = (row: string, value: number, max: number) => {
		const v = Math.max(0, Math.min(max, Math.floor(value)));
		setQty((prev) => ({ ...prev, [row]: v }));
	};

	const canSubmit =
		!!opts && opts.mode !== "blocked" && selection.length > 0 && !!reason.trim() && refund !== null && !previewing && !busy;

	const submit = async () => {
		if (!canSubmit) return;
		setBusy(true);
		setError("");
		try {
			const res = await api.returnOrder(invoiceName, selection, reason.trim(), requestId.current);
			onDone(res);
		} catch (err) {
			setError((err as Error).message);
		} finally {
			setBusy(false);
		}
	};

	const currency = opts?.currency || "VND";

	return (
		<div className="pos-modal-backdrop" onClick={busy ? undefined : onClose}>
			<div
				className="pos-modal pos-modal--return"
				role="dialog"
				aria-modal="true"
				aria-labelledby="pos-return-title"
				onClick={(e) => e.stopPropagation()}
			>
				<div className="pos-modal__header">
					<h3 id="pos-return-title">Trả đơn {shortOrderNo(invoiceName)}</h3>
					<button type="button" className="pos-modal__close" aria-label="Đóng" onClick={onClose} disabled={busy}>
						×
					</button>
				</div>
				<div className="pos-confirm">
					{loadError ? <div className="pos-alert pos-alert--error">{loadError}</div> : null}
					{!opts && !loadError ? <p className="pos-muted">Đang tải…</p> : null}
					{opts ? (
						<>
							{opts.mode === "blocked" ? (
								<div className="pos-alert pos-alert--error">{opts.reason}</div>
							) : fullOnly ? (
								<div className="pos-alert pos-alert--warn">{opts.reason}</div>
							) : null}
							<ul className="pos-return__lines">
								{opts.lines.map((l) => {
									const opt = formatOptions(l.options);
									const max = l.returnable_qty;
									const value = qty[l.row] || 0;
									const disabled = l.locked || max <= 0 || fullOnly || opts.mode === "blocked";
									return (
										<li key={l.row} className={`pos-return__line${disabled && !fullOnly ? " is-locked" : ""}`}>
											<div className="pos-return__info">
												<div className="pos-return__name">
													{l.item_name}
													{l.size ? ` · ${l.size}` : ""}
													{l.is_free_item ? <span className="pos-tag"> Tặng</span> : null}
												</div>
												{opt ? <div className="pos-return__opts">{opt}</div> : null}
												<div className="pos-return__meta">
													Đã mua {l.qty}
													{l.returned_qty ? ` · đã trả ${l.returned_qty}` : ""}
													{l.locked ? <span className="pos-return__lock"> · {l.lock_reason}</span> : null}
												</div>
											</div>
											<div className="pos-return__qty">
												<button
													type="button"
													className="pos-btn pos-btn--ghost"
													aria-label={`Bớt ${l.item_name}`}
													disabled={disabled || value <= 0}
													onClick={() => change(l.row, value - 1, max)}
												>
													−
												</button>
												<span aria-live="polite">
													{value}/{max}
												</span>
												<button
													type="button"
													className="pos-btn pos-btn--ghost"
													aria-label={`Thêm ${l.item_name}`}
													disabled={disabled || value >= max}
													onClick={() => change(l.row, value + 1, max)}
												>
													+
												</button>
											</div>
										</li>
									);
								})}
							</ul>
							{opts.mode !== "blocked" ? (
								<>
									<label className="pos-return__reason">
										<span>Lý do trả hàng (bắt buộc)</span>
										<textarea
											className="pos-input pos-textarea"
											rows={2}
											maxLength={500}
											placeholder="Ví dụ: khách đổi ý, món không đúng yêu cầu"
											value={reason}
											onChange={(e) => setReason(e.target.value)}
										/>
									</label>
									<div className="pos-return__refund" aria-live="polite">
										{previewing ? (
											<span className="pos-muted">Đang tính tiền hoàn…</span>
										) : refund !== null ? (
											<strong>Hoàn tiền mặt {formatMoney(refund, currency)}</strong>
										) : (
											<span className="pos-muted">Chọn món cần trả</span>
										)}
										<div className="pos-muted">
											Đã thu {formatMoney(opts.paid, currency)}
											{opts.refunded ? ` · đã hoàn ${formatMoney(opts.refunded, currency)}` : ""}
										</div>
									</div>
								</>
							) : null}
							{previewError ? <div className="pos-alert pos-alert--error">{previewError}</div> : null}
							{error ? <div className="pos-alert pos-alert--error">{error}</div> : null}
							<div className="pos-confirm__actions">
								<button type="button" className="pos-btn" onClick={onClose} disabled={busy}>
									Đóng
								</button>
								{opts.mode !== "blocked" ? (
									<button type="button" className="pos-btn pos-btn--danger-solid" disabled={!canSubmit} onClick={submit}>
										{busy
											? "Đang trả…"
											: refund !== null
												? `Xác nhận hoàn tiền mặt ${formatMoney(refund, currency)}`
												: "Xác nhận trả"}
									</button>
								) : null}
							</div>
						</>
					) : null}
				</div>
			</div>
		</div>
	);
}
