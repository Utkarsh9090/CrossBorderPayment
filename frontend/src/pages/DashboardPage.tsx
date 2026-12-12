import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Clock, Send, Wallet } from "lucide-react";
import { apiRequest } from "../lib/api";
import { formatDateTime, formatMoney } from "../lib/format";
import type { DashboardSummary } from "../types/api";

export function DashboardPage({ onNavigate }: { onNavigate: (tab: string) => void }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: () => apiRequest<DashboardSummary>("/dashboard/summary"),
    refetchInterval: 10000,
  });

  if (isLoading) {
    return <div className="p-6 text-sm text-slate-500">Loading dashboard metrics...</div>;
  }
  if (error || !data) {
    return <div className="p-6 text-sm text-rose-600">Failed to load dashboard summary.</div>;
  }

  const cards = [
    {
      label: "Pending Approvals",
      value: data.pending_approvals_count,
      icon: Clock,
      color: "text-amber-600 bg-amber-50",
      action: () => onNavigate("approvals"),
    },
    {
      label: "In-Flight Payments",
      value: data.in_flight_payments_count,
      icon: Send,
      color: "text-indigo-600 bg-indigo-50",
      action: () => onNavigate("payments"),
    },
    {
      label: "Failed / Returned",
      value: data.failed_payments_count,
      icon: AlertTriangle,
      color: "text-rose-600 bg-rose-50",
      action: () => onNavigate("payments"),
    },
    {
      label: "Delivered Payments",
      value: data.delivered_payments_count,
      icon: CheckCircle2,
      color: "text-emerald-600 bg-emerald-50",
      action: () => onNavigate("payments"),
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Treasury & Payout Overview</h2>
          <p className="text-sm text-slate-500">
            Base currency: <span className="font-semibold text-slate-700">{data.base_currency}</span> · Invoices needing review: {data.needs_review_invoices_count}
          </p>
        </div>
        <button
          onClick={() => onNavigate("invoices")}
          className="px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium transition"
        >
          + Upload Invoice
        </button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <button
              key={card.label}
              onClick={card.action}
              className="text-left bg-white rounded-xl border border-slate-200 p-5 hover:border-indigo-300 transition shadow-sm"
            >
              <div className="flex items-center justify-between mb-3">
                <span className="text-xs font-medium text-slate-500 uppercase tracking-wider">
                  {card.label}
                </span>
                <span className={`p-2 rounded-lg ${card.color}`}>
                  <Icon className="h-4 w-4" />
                </span>
              </div>
              <div className="text-3xl font-bold text-slate-900">{card.value}</div>
            </button>
          );
        })}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-500 uppercase mb-1">
            <Wallet className="h-4 w-4 text-emerald-600" />
            Total Settled ({data.base_currency})
          </div>
          <div className="text-2xl font-bold text-slate-900">
            {formatMoney(data.total_settled_base_minor, data.base_currency)}
          </div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
          <div className="text-xs font-medium text-slate-500 uppercase mb-1">
            Total Provider Fees Paid
          </div>
          <div className="text-2xl font-bold text-slate-900">
            {formatMoney(data.total_fees_base_minor, data.base_currency)}
          </div>
        </div>
        <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
          <div className="text-xs font-medium text-slate-500 uppercase mb-1">
            Total FX Spread Paid
          </div>
          <div className="text-2xl font-bold text-slate-900">
            {formatMoney(data.total_fx_spread_base_minor, data.base_currency)}
          </div>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
          <h3 className="font-semibold text-slate-900">Recent Audit Activity</h3>
          <span className="text-xs text-slate-500">Latest 15 state-changing events</span>
        </div>
        <div className="divide-y divide-slate-100">
          {data.recent_activity.length === 0 ? (
            <div className="p-6 text-sm text-slate-500">No activity recorded yet.</div>
          ) : (
            data.recent_activity.map((item) => (
              <div key={item.id} className="px-5 py-3 flex items-center justify-between text-sm">
                <div>
                  <span className="font-mono text-xs bg-slate-100 text-slate-800 px-2 py-0.5 rounded mr-2">
                    {item.action}
                  </span>
                  <span className="text-slate-600">
                    {item.entity_type} · <span className="font-mono text-xs">{item.entity_id.slice(0, 8)}</span>
                  </span>
                </div>
                <span className="text-xs text-slate-400">{formatDateTime(item.created_at)}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
