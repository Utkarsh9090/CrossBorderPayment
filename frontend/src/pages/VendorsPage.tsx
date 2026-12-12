import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Plus } from "lucide-react";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { ApiError, apiRequest } from "../lib/api";
import type { Vendor } from "../types/api";

export function VendorsPage() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const canMutate = user?.role === "maker" || user?.role === "admin";

  const [showCreate, setShowCreate] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({
    name: "",
    country: "DE",
    tax_id: "",
    default_currency: "EUR",
    iban_or_account: "",
    swift_bic: "",
    bank_name: "",
  });

  const { data: vendors = [], isLoading } = useQuery({
    queryKey: ["vendors"],
    queryFn: () => apiRequest<Vendor[]>("/vendors"),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      apiRequest<Vendor>("/vendors", {
        method: "POST",
        body: JSON.stringify({
          name: form.name,
          country: form.country.toUpperCase(),
          tax_id: form.tax_id || null,
          default_currency: form.default_currency.toUpperCase(),
          bank_account: {
            iban_or_account: form.iban_or_account,
            swift_bic: form.swift_bic,
            bank_name: form.bank_name,
            currency: form.default_currency.toUpperCase(),
          },
        }),
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["vendors"] });
      setShowCreate(false);
      setError(null);
      setForm({
        name: "",
        country: "DE",
        tax_id: "",
        default_currency: "EUR",
        iban_or_account: "",
        swift_bic: "",
        bank_name: "",
      });
    },
    onError: (err) => {
      setError(err instanceof ApiError ? err.message : "Failed to create vendor");
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    createMutation.mutate();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">International Vendors</h2>
          <p className="text-sm text-slate-500">
            Verified supplier profiles with encrypted, masked bank details and IBAN/SWIFT checksum validation.
          </p>
        </div>
        {canMutate && (
          <button
            onClick={() => setShowCreate(!showCreate)}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium"
          >
            <Plus className="h-4 w-4" />
            Add Vendor
          </button>
        )}
      </div>

      {showCreate && canMutate && (
        <form
          onSubmit={handleSubmit}
          className="bg-white rounded-xl border border-slate-200 shadow-sm p-5 space-y-4"
        >
          <h3 className="font-semibold text-sm text-slate-900">New Foreign Supplier</h3>
          {error && (
            <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
              {error}
            </div>
          )}
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <input
              placeholder="Vendor Legal Name"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm md:col-span-2"
              required
            />
            <input
              placeholder="Country (DE, GB, US)"
              maxLength={2}
              value={form.country}
              onChange={(e) => setForm({ ...form, country: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm uppercase"
              required
            />
            <select
              value={form.default_currency}
              onChange={(e) => setForm({ ...form, default_currency: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
            >
              <option value="EUR">EUR</option>
              <option value="GBP">GBP</option>
              <option value="USD">USD</option>
            </select>
            <input
              placeholder="Tax / VAT ID"
              value={form.tax_id}
              onChange={(e) => setForm({ ...form, tax_id: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />
            <input
              placeholder="IBAN or Account #"
              value={form.iban_or_account}
              onChange={(e) => setForm({ ...form, iban_or_account: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-mono"
              required
            />
            <input
              placeholder="SWIFT / BIC"
              value={form.swift_bic}
              onChange={(e) => setForm({ ...form, swift_bic: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-mono uppercase"
              required
            />
            <input
              placeholder="Bank Name"
              value={form.bank_name}
              onChange={(e) => setForm({ ...form, bank_name: e.target.value })}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              required
            />
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="px-4 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold"
            >
              {createMutation.isPending ? "Saving..." : "Save Vendor"}
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="text-sm text-slate-500">Loading vendors...</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {vendors.map((v) => (
            <div key={v.id} className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
              <div className="flex items-start justify-between gap-2 mb-3">
                <div className="flex items-center gap-2">
                  <Building2 className="h-5 w-5 text-indigo-600" />
                  <div>
                    <h3 className="font-bold text-sm text-slate-900">{v.name}</h3>
                    <div className="text-xs text-slate-500">
                      {v.country} · {v.default_currency} {v.tax_id ? `· ${v.tax_id}` : ""}
                    </div>
                  </div>
                </div>
                <StatusBadge status={v.status} />
              </div>

              <div className="space-y-2 pt-2 border-t border-slate-100">
                {v.bank_accounts.map((ba) => (
                  <div key={ba.id} className="text-xs bg-slate-50 rounded-lg p-2.5">
                    <div className="font-semibold text-slate-800">{ba.bank_name}</div>
                    <div className="font-mono text-slate-600 mt-0.5">
                      {ba.masked_account} · {ba.swift_bic} ({ba.currency})
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
