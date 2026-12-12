import { useQuery } from "@tanstack/react-query";
import { BookOpenCheck, Scale } from "lucide-react";
import { StatusBadge } from "../components/StatusBadge";
import { apiRequest } from "../lib/api";
import { formatDateTime, formatMoney } from "../lib/format";
import type {
  LedgerTransaction,
  ReconciliationItem,
  ReconciliationSummary,
  TrialBalanceRow,
} from "../types/api";

function RecList({
  title,
  items,
  emptyMsg,
}: {
  title: string;
  items: ReconciliationItem[];
  emptyMsg: string;
}) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
      <div className="px-4 py-3 border-b border-slate-200 font-semibold text-sm flex items-center justify-between">
        <span>{title}</span>
        <span className="text-xs text-slate-500">{items.length}</span>
      </div>
      {items.length === 0 ? (
        <div className="p-4 text-xs text-slate-500">{emptyMsg}</div>
      ) : (
        <div className="divide-y divide-slate-100">
          {items.map((item) => (
            <div key={item.invoice_id} className="px-4 py-3 flex items-center justify-between text-xs">
              <div>
                <div className="font-semibold text-slate-800">
                  {item.invoice_number || item.invoice_id.slice(0, 8)} ·{" "}
                  <span className="font-mono">
                    {formatMoney(item.invoice_amount_minor, item.invoice_currency)}
                  </span>
                </div>
                <div className="text-slate-500 mt-0.5">{item.note}</div>
              </div>
              <div className="flex items-center gap-2">
                <StatusBadge status={item.invoice_status} />
                <StatusBadge status={item.status} />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function LedgerReconciliationPage() {
  const { data: rec } = useQuery({
    queryKey: ["reconciliation"],
    queryFn: () => apiRequest<ReconciliationSummary>("/reconciliation"),
  });

  const { data: txs = [] } = useQuery({
    queryKey: ["ledger-transactions"],
    queryFn: () => apiRequest<LedgerTransaction[]>("/ledger/transactions"),
  });

  const { data: trial = [] } = useQuery({
    queryKey: ["ledger-trial-balance"],
    queryFn: () => apiRequest<TrialBalanceRow[]>("/ledger/trial-balance"),
  });

  const totalDebits = trial.reduce((acc, r) => acc + r.debit_minor, 0);
  const totalCredits = trial.reduce((acc, r) => acc + r.credit_minor, 0);

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-bold text-slate-900">Reconciliation & Double-Entry Ledger</h2>
        <p className="text-sm text-slate-500">
          Automatic invoice-to-payment matching on delivery and append-only integer-minor-unit ledger.
        </p>
      </div>

      {/* Reconciliation Lists */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <RecList
          title="Matched (Paid)"
          items={rec?.matched || []}
          emptyMsg="No settled invoices matched yet."
        />
        <RecList
          title="Unmatched (In-Flight)"
          items={rec?.unmatched || []}
          emptyMsg="No approved or in-flight payments awaiting delivery."
        />
        <RecList
          title="Exceptions"
          items={rec?.exceptions || []}
          emptyMsg="Zero reconciliation exceptions."
        />
      </div>

      {/* Trial Balance */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center justify-between">
          <div className="flex items-center gap-2 font-semibold text-sm text-slate-900">
            <Scale className="h-4 w-4 text-indigo-600" />
            Trial Balance (Debits = Credits Invariant)
          </div>
          <span
            className={`text-xs font-mono px-2.5 py-1 rounded-full font-semibold ${
              totalDebits === totalCredits
                ? "bg-emerald-100 text-emerald-800"
                : "bg-rose-100 text-rose-800"
            }`}
          >
            {totalDebits === totalCredits ? "BALANCED" : "UNBALANCED"} ·{" "}
            {formatMoney(totalDebits, "INR")}
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-50 text-slate-500 uppercase">
              <tr>
                <th className="px-4 py-2.5">Code</th>
                <th className="px-4 py-2.5">Account</th>
                <th className="px-4 py-2.5">Type</th>
                <th className="px-4 py-2.5 text-right">Debits</th>
                <th className="px-4 py-2.5 text-right">Credits</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {trial.map((row) => (
                <tr key={row.account_code}>
                  <td className="px-4 py-2.5 font-mono font-semibold">{row.account_code}</td>
                  <td className="px-4 py-2.5 text-slate-800">{row.account_name}</td>
                  <td className="px-4 py-2.5 text-slate-500">{row.account_type}</td>
                  <td className="px-4 py-2.5 text-right font-mono">
                    {formatMoney(row.debit_minor, row.currency)}
                  </td>
                  <td className="px-4 py-2.5 text-right font-mono">
                    {formatMoney(row.credit_minor, row.currency)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Ledger Journal Entries */}
      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-200 flex items-center gap-2 font-semibold text-sm text-slate-900">
          <BookOpenCheck className="h-4 w-4 text-indigo-600" />
          Append-Only Journal Transactions ({txs.length})
        </div>
        {txs.length === 0 ? (
          <div className="p-6 text-sm text-slate-500">
            No journal transactions posted yet. Deliver a payment to generate settlement entries.
          </div>
        ) : (
          <div className="divide-y divide-slate-200">
            {txs.map((tx) => (
              <div key={tx.id} className="p-4 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-900">{tx.description}</span>
                  <span className="text-slate-400">{formatDateTime(tx.posted_at)}</span>
                </div>
                <div className="grid grid-cols-1 gap-1 bg-slate-50 rounded-lg p-2.5">
                  {tx.entries.map((e) => (
                    <div
                      key={e.id}
                      className="flex items-center justify-between text-xs font-mono"
                    >
                      <span className="text-slate-700">
                        {e.account_code} {e.account_name}
                      </span>
                      <span
                        className={
                          e.direction === "debit" ? "text-slate-900" : "text-indigo-700"
                        }
                      >
                        {e.direction.toUpperCase()} {formatMoney(e.amount_minor, e.currency)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
