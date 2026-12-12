import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, X, ShieldAlert } from "lucide-react";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { ApiError, apiRequest } from "../lib/api";
import { formatDateTime, formatMoney } from "../lib/format";
import type { ApprovalDetail } from "../types/api";

export function ApprovalsPage() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [ackMap, setAckMap] = useState<Record<string, boolean>>({});
  const [rejectReason, setRejectReason] = useState<Record<string, string>>({});
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; msg: string } | null>(null);

  const canDecide = user?.role === "checker" || user?.role === "admin";

  const { data: approvals = [], isLoading } = useQuery({
    queryKey: ["approvals"],
    queryFn: () => apiRequest<ApprovalDetail[]>("/approvals"),
  });

  const approveMutation = useMutation({
    mutationFn: ({ id, acknowledge_warnings }: { id: string; acknowledge_warnings: boolean }) =>
      apiRequest<ApprovalDetail>(`/approvals/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({ acknowledge_warnings }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      setFeedback({ type: "ok", msg: "Payment request approved! Maker can now execute payment." });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Approval failed" });
    },
  });

  const rejectMutation = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      apiRequest<ApprovalDetail>(`/approvals/${id}/reject`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      setFeedback({ type: "ok", msg: "Approval request rejected." });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Rejection failed" });
    },
  });

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-bold text-slate-900">Maker-Checker Approvals</h2>
        <p className="text-sm text-slate-500">
          Review invoice, beneficiary bank details, compliance results, and total FX cost before authorizing payout.
        </p>
      </div>

      {feedback && (
        <div
          className={`rounded-lg px-4 py-3 text-sm border ${
            feedback.type === "ok"
              ? "bg-emerald-50 border-emerald-200 text-emerald-800"
              : "bg-rose-50 border-rose-200 text-rose-800"
          }`}
        >
          {feedback.msg}
        </div>
      )}

      {isLoading ? (
        <div className="text-sm text-slate-500">Loading approval queue...</div>
      ) : approvals.length === 0 ? (
        <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
          No approval requests yet. Submit a quoted invoice as Maker to create one.
        </div>
      ) : (
        <div className="space-y-4">
          {approvals.map((ap) => {
            const isSameUser = user?.id === ap.requested_by;
            const hasWarnings = ap.validation_results.some(
              (v) => v.result === "warn" && !v.acknowledged_by,
            );
            return (
              <div
                key={ap.id}
                className="bg-white rounded-xl border border-slate-200 shadow-sm p-5 space-y-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-base text-slate-900">
                        {ap.invoice_number || ap.invoice_id.slice(0, 8)}
                      </span>
                      <StatusBadge status={ap.decision} />
                    </div>
                    <div className="text-xs text-slate-500 mt-0.5">
                      Vendor: <span className="font-medium text-slate-700">{ap.vendor_name}</span> ({ap.vendor_country}) ·
                      Bank: <span className="font-mono">{ap.masked_bank_account}</span> ({ap.swift_bic})
                    </div>
                  </div>
                  <div className="text-right">
                    <div className="text-lg font-bold font-mono text-slate-900">
                      {formatMoney(ap.quote.total_cost_minor, ap.quote.source_currency)}
                    </div>
                    <div className="text-xs text-slate-500">
                      Pays {formatMoney(ap.quote.target_amount_minor, ap.quote.target_currency)} via{" "}
                      <span className="uppercase font-semibold">{ap.quote.provider}</span>
                    </div>
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 bg-slate-50 rounded-lg p-3 text-xs">
                  <div>
                    <span className="text-slate-500 block">FX Rate</span>
                    <span className="font-mono font-semibold">{ap.quote.rate}</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block">Spread</span>
                    <span className="font-mono font-semibold">{ap.quote.spread_bps} bps</span>
                  </div>
                  <div>
                    <span className="text-slate-500 block">Provider Fee</span>
                    <span className="font-mono font-semibold">
                      {formatMoney(ap.quote.fee_minor, ap.quote.source_currency)}
                    </span>
                  </div>
                  <div>
                    <span className="text-slate-500 block">Approval Expires</span>
                    <span className="font-semibold">{formatDateTime(ap.expires_at)}</span>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  {ap.validation_results.map((vr) => (
                    <span
                      key={vr.id}
                      className="inline-flex items-center gap-1.5 text-xs bg-slate-100 rounded-md px-2.5 py-1"
                    >
                      <span className="font-medium">{vr.check_type}:</span>
                      <StatusBadge status={vr.result} />
                    </span>
                  ))}
                </div>

                {ap.decision === "pending" && (
                  <div className="pt-2 border-t border-slate-100 space-y-3">
                    {isSameUser && (
                      <div className="flex items-center gap-2 text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2">
                        <ShieldAlert className="h-4 w-4 shrink-0" />
                        Maker-checker rule: you requested this payment, so a different Checker user must approve or reject it.
                      </div>
                    )}

                    {hasWarnings && canDecide && !isSameUser && (
                      <label className="flex items-center gap-2 text-xs text-amber-900 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={Boolean(ackMap[ap.id])}
                          onChange={(e) => setAckMap({ ...ackMap, [ap.id]: e.target.checked })}
                        />
                        I explicitly acknowledge all compliance warnings (including any bank detail mismatch).
                      </label>
                    )}

                    {canDecide && !isSameUser && (
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          onClick={() =>
                            approveMutation.mutate({
                              id: ap.id,
                              acknowledge_warnings: Boolean(ackMap[ap.id]),
                            })
                          }
                          disabled={approveMutation.isPending}
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold"
                        >
                          <Check className="h-4 w-4" />
                          Approve Payment
                        </button>
                        <input
                          placeholder="Mandatory rejection reason..."
                          value={rejectReason[ap.id] || ""}
                          onChange={(e) =>
                            setRejectReason({ ...rejectReason, [ap.id]: e.target.value })
                          }
                          className="flex-1 min-w-[200px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                        />
                        <button
                          onClick={() =>
                            rejectMutation.mutate({
                              id: ap.id,
                              reason: rejectReason[ap.id] || "",
                            })
                          }
                          disabled={rejectMutation.isPending || !(rejectReason[ap.id] || "").trim()}
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold disabled:opacity-50"
                        >
                          <X className="h-4 w-4" />
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {ap.reason && (
                  <div className="text-xs text-slate-600">
                    Decision note: <span className="font-medium">{ap.reason}</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
