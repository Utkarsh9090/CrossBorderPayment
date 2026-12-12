import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Shield } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../lib/api";
import { formatDateTime } from "../lib/format";
import type { AuditLogEntry } from "../types/api";

export function AuditLogPage() {
  const { user } = useAuth();
  const [entityType, setEntityType] = useState("");
  const [action, setAction] = useState("");

  const canView = user?.role === "auditor" || user?.role === "admin";

  const params = new URLSearchParams();
  if (entityType) params.set("entity_type", entityType);
  if (action) params.set("action", action);
  const qs = params.toString() ? `?${params.toString()}` : "";

  const { data: logs = [], isLoading } = useQuery({
    queryKey: ["audit-log", entityType, action],
    queryFn: () => apiRequest<AuditLogEntry[]>(`/audit-log${qs}`),
    enabled: canView,
  });

  if (!canView) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-600">
        Audit log inspection is restricted to <span className="font-semibold">auditor</span> and{" "}
        <span className="font-semibold">admin</span> roles.
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Immutable Audit Trail</h2>
          <p className="text-sm text-slate-500">
            Append-only log with SHA-256 hash chaining (UPDATE and DELETE prohibited at DB level).
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={entityType}
            onChange={(e) => setEntityType(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs bg-white"
          >
            <option value="">All Entities</option>
            <option value="invoice">invoice</option>
            <option value="vendor">vendor</option>
            <option value="approval">approval</option>
            <option value="payment">payment</option>
            <option value="reconciliation">reconciliation</option>
            <option value="user">user</option>
          </select>
          <input
            placeholder="Filter action (e.g. payment.created)"
            value={action}
            onChange={(e) => setAction(e.target.value)}
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs bg-white"
          />
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
        {isLoading ? (
          <div className="p-4 text-sm text-slate-500">Loading audit logs...</div>
        ) : (
          <div className="divide-y divide-slate-100">
            {logs.map((entry) => (
              <div key={entry.id} className="p-4 space-y-1.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Shield className="h-3.5 w-3.5 text-indigo-600" />
                    <span className="font-mono font-semibold bg-slate-100 px-2 py-0.5 rounded">
                      {entry.action}
                    </span>
                    <span className="text-slate-600">
                      {entry.entity_type} · <span className="font-mono">{entry.entity_id}</span>
                    </span>
                  </div>
                  <span className="text-slate-400">{formatDateTime(entry.created_at)}</span>
                </div>
                <div className="font-mono text-[11px] text-slate-500 truncate">
                  hash: {entry.hash} (prev: {entry.prev_hash || "GENESIS"})
                </div>
                {entry.after_json && (
                  <pre className="bg-slate-50 rounded p-2 text-[11px] text-slate-700 overflow-x-auto">
                    {JSON.stringify(entry.after_json)}
                  </pre>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
