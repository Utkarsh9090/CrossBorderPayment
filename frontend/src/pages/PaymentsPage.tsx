import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Play } from "lucide-react";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { ApiError, apiRequest } from "../lib/api";
import { formatDateTime, formatMoney } from "../lib/format";
import type { Payment, PaymentEvent } from "../types/api";

export function PaymentsPage() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState("");
  const [currencyFilter, setCurrencyFilter] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const canSimulate = user?.role !== "auditor";

  const queryParams = new URLSearchParams();
  if (statusFilter) queryParams.set("status", statusFilter);
  if (currencyFilter) queryParams.set("currency", currencyFilter);
  const qs = queryParams.toString() ? `?${queryParams.toString()}` : "";

  const { data: payments = [], isLoading } = useQuery({
    queryKey: ["payments", statusFilter, currencyFilter],
    queryFn: () => apiRequest<Payment[]>(`/payments${qs}`),
    refetchInterval: 5000,
  });

  useEffect(() => {
    if (!selectedId && payments.length > 0) setSelectedId(payments[0].id);
  }, [payments, selectedId]);

  const { data: events = [] } = useQuery({
    queryKey: ["payment-events", selectedId],
    queryFn: () => apiRequest<PaymentEvent[]>(`/payments/${selectedId}/events`),
    enabled: Boolean(selectedId),
    refetchInterval: 5000,
  });

  const advanceMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      apiRequest<Payment>(`/payments/${id}/advance-sandbox`, {
        method: "POST",
        body: JSON.stringify({ status }),
      }),
    onSuccess: (pay) => {
      queryClient.invalidateQueries({ queryKey: ["payments"] });
      queryClient.invalidateQueries({ queryKey: ["payment-events", pay.id] });
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["reconciliation"] });
      queryClient.invalidateQueries({ queryKey: ["ledger-transactions"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      setFeedback(`Webhook processed: payment is now ${pay.status}`);
    },
    onError: (err) => {
      setFeedback(err instanceof ApiError ? err.message : "Failed to simulate webhook");
    },
  });

  const selectedPayment = payments.find((p) => p.id === selectedId) || null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Payments & Tracking Timeline</h2>
          <p className="text-sm text-slate-500">
            Idempotent payment execution, outbox delivery, and HMAC-verified provider webhook timeline.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs bg-white"
          >
            <option value="">All Statuses</option>
            <option value="CREATED">CREATED</option>
            <option value="SUBMITTED">SUBMITTED</option>
            <option value="PROCESSING">PROCESSING</option>
            <option value="SENT">SENT</option>
            <option value="DELIVERED">DELIVERED</option>
            <option value="FAILED">FAILED</option>
            <option value="RETURNED">RETURNED</option>
          </select>
          <select
            value={currencyFilter}
            onChange={(e) => setCurrencyFilter(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs bg-white"
          >
            <option value="">All Currencies</option>
            <option value="EUR">EUR</option>
            <option value="GBP">GBP</option>
            <option value="USD">USD</option>
          </select>
        </div>
      </div>

      {feedback && (
        <div className="rounded-lg bg-indigo-50 border border-indigo-200 px-4 py-2.5 text-sm text-indigo-800">
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-7 bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 font-semibold text-sm">
            Payment History ({payments.length})
          </div>
          {isLoading ? (
            <div className="p-4 text-sm text-slate-500">Loading...</div>
          ) : payments.length === 0 ? (
            <div className="p-6 text-sm text-slate-500">
              No payments yet. Approve an invoice and click "Execute Payment".
            </div>
          ) : (
            <div className="divide-y divide-slate-100">
              {payments.map((p) => (
                <button
                  key={p.id}
                  onClick={() => setSelectedId(p.id)}
                  className={`w-full text-left p-4 hover:bg-slate-50 transition ${
                    selectedId === p.id ? "bg-indigo-50/70 border-l-4 border-indigo-600" : ""
                  }`}
                >
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-mono text-xs text-slate-500">
                      {p.provider.toUpperCase()} · {p.provider_payment_id || p.id.slice(0, 8)}
                    </span>
                    <StatusBadge status={p.status} />
                  </div>
                  <div className="flex items-baseline justify-between">
                    <span className="font-bold text-sm text-slate-900 font-mono">
                      {formatMoney(p.amount_minor, p.currency)} →{" "}
                      {formatMoney(p.target_amount_minor, p.target_currency)}
                    </span>
                    <span className="text-xs text-slate-400">{formatDateTime(p.created_at)}</span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="lg:col-span-5 bg-white rounded-xl border border-slate-200 shadow-sm p-5 space-y-4">
          {!selectedPayment ? (
            <div className="text-sm text-slate-500">Select a payment to view its timeline.</div>
          ) : (
            <>
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 font-semibold text-sm text-slate-900">
                  <Activity className="h-4 w-4 text-indigo-600" />
                  Live Event Timeline
                </div>
                <StatusBadge status={selectedPayment.status} />
              </div>

              <div className="text-xs text-slate-500 font-mono break-all">
                Idempotency Key: {selectedPayment.idempotency_key}
              </div>

              {canSimulate &&
                !["DELIVERED", "FAILED", "RETURNED", "CANCELLED"].includes(selectedPayment.status) && (
                  <div className="rounded-lg bg-slate-50 border border-slate-200 p-3 space-y-2">
                    <div className="text-xs font-semibold text-slate-700">
                      Sandbox Provider Webhook Simulator
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {["PROCESSING", "SENT", "DELIVERED", "FAILED"].map((st) => (
                        <button
                          key={st}
                          onClick={() =>
                            advanceMutation.mutate({ id: selectedPayment.id, status: st })
                          }
                          disabled={advanceMutation.isPending}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium disabled:opacity-50"
                        >
                          <Play className="h-3 w-3" />
                          {st}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

              <div className="space-y-3 pt-2">
                {events.map((ev) => (
                  <div key={ev.id} className="relative pl-5 border-l-2 border-indigo-200 pb-2">
                    <div className="absolute -left-[7px] top-1 h-3 w-3 rounded-full bg-indigo-600" />
                    <div className="flex items-center justify-between">
                      <StatusBadge status={ev.event_type} />
                      <span className="text-[11px] text-slate-400">
                        {formatDateTime(ev.occurred_at)}
                      </span>
                    </div>
                    <div className="text-[11px] font-mono text-slate-500 mt-1">
                      Event ID: {ev.provider_event_id}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
