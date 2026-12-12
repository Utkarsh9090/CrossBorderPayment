import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileUp, CheckCircle2, AlertTriangle, XCircle, Sparkles, Send } from "lucide-react";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import { ApiError, apiRequest, fetchProtectedBlobUrl } from "../lib/api";
import { formatMoney } from "../lib/format";
import type { FXQuote, Invoice, Payment, Vendor } from "../types/api";

export function InvoicesPage({ onPaymentCreated }: { onPaymentCreated: () => void }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [strategy, setStrategy] = useState<"balanced" | "cheapest" | "fastest">("balanced");
  const [quotes, setQuotes] = useState<FXQuote[]>([]);
  const [selectedQuoteId, setSelectedQuoteId] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; msg: string } | null>(null);

  const [editForm, setEditForm] = useState({
    vendor_id: "",
    invoice_number: "",
    amount_major: "",
    currency: "EUR",
    issue_date: "",
    due_date: "",
  });

  const canMutate = user?.role === "maker" || user?.role === "admin";

  const { data: invoices = [], isLoading } = useQuery({
    queryKey: ["invoices"],
    queryFn: () => apiRequest<Invoice[]>("/invoices"),
  });

  const { data: vendors = [] } = useQuery({
    queryKey: ["vendors"],
    queryFn: () => apiRequest<Vendor[]>("/vendors"),
  });

  const { data: detailInvoice } = useQuery({
    queryKey: ["invoice", selectedId],
    queryFn: () => apiRequest<Invoice>(`/invoices/${selectedId}`),
    enabled: Boolean(selectedId),
  });

  useEffect(() => {
    if (!selectedId && invoices.length > 0) {
      setSelectedId(invoices[0].id);
    }
  }, [invoices, selectedId]);

  useEffect(() => {
    if (!detailInvoice) return;
    setEditForm({
      vendor_id: detailInvoice.vendor_id || "",
      invoice_number: detailInvoice.invoice_number || "",
      amount_major:
        detailInvoice.amount_minor !== null
          ? (detailInvoice.amount_minor / 100).toFixed(2)
          : "",
      currency: detailInvoice.currency || "EUR",
      issue_date: detailInvoice.issue_date || "",
      due_date: detailInvoice.due_date || "",
    });
    setQuotes([]);
    setSelectedQuoteId(detailInvoice.selected_quote_id);
  }, [detailInvoice]);

  useEffect(() => {
    let activeUrl: string | null = null;
    if (!selectedId) {
      setPreviewUrl(null);
      return;
    }
    fetchProtectedBlobUrl(`/invoices/${selectedId}/file`)
      .then((url) => {
        activeUrl = url;
        setPreviewUrl(url);
      })
      .catch(() => setPreviewUrl(null));
    return () => {
      if (activeUrl) URL.revokeObjectURL(activeUrl);
    };
  }, [selectedId]);

  const uploadMutation = useMutation({
    mutationFn: async (file: File) => {
      const fd = new FormData();
      fd.append("file", file);
      return apiRequest<Invoice>("/invoices", { method: "POST", body: fd });
    },
    onSuccess: (inv) => {
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      setSelectedId(inv.id);
      setFeedback({ type: "ok", msg: `Uploaded and extracted ${inv.file_name} (${inv.status})` });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Upload failed" });
    },
  });

  const patchMutation = useMutation({
    mutationFn: async () => {
      if (!detailInvoice) throw new Error("No invoice selected");
      const minor = editForm.amount_major
        ? Math.round(Number(editForm.amount_major) * 100)
        : undefined;
      return apiRequest<Invoice>(`/invoices/${detailInvoice.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          vendor_id: editForm.vendor_id || null,
          invoice_number: editForm.invoice_number || null,
          amount_minor: minor,
          currency: editForm.currency || null,
          issue_date: editForm.issue_date || null,
          due_date: editForm.due_date || null,
          version: detailInvoice.version,
        }),
      });
    },
    onSuccess: (inv) => {
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["invoice", inv.id] });
      setFeedback({ type: "ok", msg: "Invoice fields saved. Click Re-run Validation to verify." });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Update failed" });
    },
  });

  const validateMutation = useMutation({
    mutationFn: async () => {
      if (!detailInvoice) throw new Error("No invoice selected");
      return apiRequest<Invoice>(`/invoices/${detailInvoice.id}/validate`, { method: "POST" });
    },
    onSuccess: (inv) => {
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["invoice", inv.id] });
      setFeedback({ type: "ok", msg: `Validation completed: status is ${inv.status}` });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Validation failed" });
    },
  });

  const quoteMutation = useMutation({
    mutationFn: async () => {
      if (!detailInvoice) throw new Error("No invoice selected");
      return apiRequest<FXQuote[]>(
        `/invoices/${detailInvoice.id}/quotes?strategy=${strategy}`,
        { method: "POST" },
      );
    },
    onSuccess: (data) => {
      setQuotes(data);
      const rec = data.find((q) => q.recommended) || data[0];
      if (rec) setSelectedQuoteId(rec.id);
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      if (detailInvoice) queryClient.invalidateQueries({ queryKey: ["invoice", detailInvoice.id] });
      setFeedback({ type: "ok", msg: `Fetched ${data.length} live FX quotes (${strategy} strategy).` });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Quote fetch failed" });
    },
  });

  const submitApprovalMutation = useMutation({
    mutationFn: async () => {
      if (!detailInvoice || !selectedQuoteId) throw new Error("Select a quote first");
      return apiRequest(`/invoices/${detailInvoice.id}/submit-for-approval`, {
        method: "POST",
        body: JSON.stringify({ quote_id: selectedQuoteId }),
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      if (detailInvoice) queryClient.invalidateQueries({ queryKey: ["invoice", detailInvoice.id] });
      setFeedback({
        type: "ok",
        msg: "Submitted for Checker approval! Sign in as a Checker to approve.",
      });
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Submit failed" });
    },
  });

  const executePaymentMutation = useMutation({
    mutationFn: async () => {
      if (!detailInvoice) throw new Error("No invoice selected");
      const idemKey = crypto.randomUUID();
      return apiRequest<Payment>("/payments", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: JSON.stringify({
          invoice_id: detailInvoice.id,
          quote_id: detailInvoice.selected_quote_id,
        }),
      });
    },
    onSuccess: (pay) => {
      queryClient.invalidateQueries({ queryKey: ["invoices"] });
      queryClient.invalidateQueries({ queryKey: ["payments"] });
      if (detailInvoice) queryClient.invalidateQueries({ queryKey: ["invoice", detailInvoice.id] });
      setFeedback({ type: "ok", msg: `Payment ${pay.id.slice(0, 8)} created (${pay.status})!` });
      onPaymentCreated();
    },
    onError: (err) => {
      setFeedback({ type: "err", msg: err instanceof ApiError ? err.message : "Payment execution failed" });
    },
  });

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) uploadMutation.mutate(file);
    e.target.value = "";
  };

  const conf = detailInvoice?.confidence_json || {};
  const confBadge = (field: string) => {
    const score = conf[field];
    if (score === undefined) return null;
    const pct = Math.round(score * 100);
    const low = score < 0.85;
    return (
      <span
        className={`ml-2 text-[11px] px-1.5 py-0.5 rounded font-mono ${
          low ? "bg-amber-100 text-amber-800" : "bg-emerald-50 text-emerald-700"
        }`}
      >
        {pct}% conf
      </span>
    );
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-900">Invoices & FX Routing</h2>
          <p className="text-sm text-slate-500">
            Upload PDF/PNG/JPG invoices, review extracted fields side-by-side, validate compliance, and compare FX routes.
          </p>
        </div>
        {canMutate && (
          <label className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium cursor-pointer transition">
            <FileUp className="h-4 w-4" />
            {uploadMutation.isPending ? "Extracting..." : "Upload Invoice"}
            <input
              type="file"
              accept=".pdf,.png,.jpg,.jpeg"
              className="hidden"
              onChange={handleFileChange}
            />
          </label>
        )}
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

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Invoice List */}
        <div className="lg:col-span-4 bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 font-semibold text-sm text-slate-800">
            Invoices ({invoices.length})
          </div>
          <div className="divide-y divide-slate-100 max-h-[680px] overflow-y-auto">
            {isLoading ? (
              <div className="p-4 text-sm text-slate-500">Loading...</div>
            ) : invoices.length === 0 ? (
              <div className="p-4 text-sm text-slate-500">Upload an invoice to get started.</div>
            ) : (
              invoices.map((inv) => (
                <button
                  key={inv.id}
                  onClick={() => setSelectedId(inv.id)}
                  className={`w-full text-left p-4 hover:bg-slate-50 transition ${
                    selectedId === inv.id ? "bg-indigo-50/70 border-l-4 border-indigo-600" : ""
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <span className="font-semibold text-sm text-slate-900 truncate">
                      {inv.invoice_number || inv.file_name}
                    </span>
                    <StatusBadge status={inv.status} />
                  </div>
                  <div className="text-xs text-slate-600 truncate">
                    {inv.vendor_name || inv.extracted_vendor_name || "Unmatched vendor"}
                  </div>
                  <div className="text-xs font-mono text-slate-800 mt-1">
                    {formatMoney(inv.amount_minor, inv.currency)}
                  </div>
                </button>
              ))
            )}
          </div>
        </div>

        {/* Side-by-side Detail + Quotes */}
        <div className="lg:col-span-8 space-y-5">
          {!detailInvoice ? (
            <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
              Select an invoice from the left panel.
            </div>
          ) : (
            <>
              <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-5">
                <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                  <div>
                    <h3 className="text-lg font-bold text-slate-900">
                      {detailInvoice.invoice_number || detailInvoice.file_name}
                    </h3>
                    <p className="text-xs text-slate-500 font-mono">
                      SHA-256: {detailInvoice.file_sha256.slice(0, 16)}… · v{detailInvoice.version}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge status={detailInvoice.status} />
                    {canMutate && detailInvoice.status === "APPROVED" && (
                      <button
                        onClick={() => executePaymentMutation.mutate()}
                        disabled={executePaymentMutation.isPending}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold transition"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {executePaymentMutation.isPending ? "Executing..." : "Execute Payment"}
                      </button>
                    )}
                  </div>
                </div>

                {/* Side-by-side document & extracted fields */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="border border-slate-200 rounded-lg bg-slate-100 overflow-hidden h-80 flex items-center justify-center">
                    {previewUrl ? (
                      detailInvoice.content_type === "application/pdf" ? (
                        <iframe
                          src={previewUrl}
                          title="Invoice PDF"
                          className="w-full h-full"
                        />
                      ) : (
                        <img
                          src={previewUrl}
                          alt="Invoice preview"
                          className="max-h-full max-w-full object-contain"
                        />
                      )
                    ) : (
                      <span className="text-xs text-slate-500">Loading document preview...</span>
                    )}
                  </div>

                  <div className="space-y-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">
                        Matched Vendor {confBadge("vendor_name")}
                      </label>
                      <select
                        value={editForm.vendor_id}
                        disabled={!canMutate}
                        onChange={(e) => setEditForm({ ...editForm, vendor_id: e.target.value })}
                        className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                      >
                        <option value="">-- Select Vendor --</option>
                        {vendors.map((v) => (
                          <option key={v.id} value={v.id}>
                            {v.name} ({v.country} / {v.default_currency})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-xs font-medium text-slate-700 mb-1">
                          Invoice # {confBadge("invoice_number")}
                        </label>
                        <input
                          value={editForm.invoice_number}
                          disabled={!canMutate}
                          onChange={(e) =>
                            setEditForm({ ...editForm, invoice_number: e.target.value })
                          }
                          className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-slate-700 mb-1">
                          Currency {confBadge("currency")}
                        </label>
                        <select
                          value={editForm.currency}
                          disabled={!canMutate}
                          onChange={(e) => setEditForm({ ...editForm, currency: e.target.value })}
                          className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                        >
                          <option value="EUR">EUR</option>
                          <option value="GBP">GBP</option>
                          <option value="USD">USD</option>
                        </select>
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label className="block text-xs font-medium text-slate-700 mb-1">
                          Amount {confBadge("total_amount")}
                        </label>
                        <input
                          value={editForm.amount_major}
                          disabled={!canMutate}
                          onChange={(e) =>
                            setEditForm({ ...editForm, amount_major: e.target.value })
                          }
                          className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-xs font-medium text-slate-700 mb-1">
                          Due Date {confBadge("due_date")}
                        </label>
                        <input
                          type="date"
                          value={editForm.due_date}
                          disabled={!canMutate}
                          onChange={(e) => setEditForm({ ...editForm, due_date: e.target.value })}
                          className="w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                        />
                      </div>
                    </div>

                    {detailInvoice.extracted_bank_masked && (
                      <div className="rounded-lg bg-slate-50 border border-slate-200 p-2.5 text-xs">
                        <div className="font-semibold text-slate-700 mb-0.5">
                          Extracted Bank Details (Encrypted at rest, masked)
                        </div>
                        <div className="font-mono text-slate-600">
                          {detailInvoice.extracted_bank_masked.iban_or_account_masked || "—"} ·{" "}
                          {detailInvoice.extracted_bank_masked.swift_bic || "—"}
                        </div>
                      </div>
                    )}

                    {canMutate && (
                      <div className="flex flex-wrap gap-2 pt-1">
                        <button
                          onClick={() => patchMutation.mutate()}
                          disabled={patchMutation.isPending}
                          className="px-3 py-1.5 rounded-lg border border-slate-300 hover:bg-slate-50 text-xs font-medium"
                        >
                          Save Corrections
                        </button>
                        <button
                          onClick={() => validateMutation.mutate()}
                          disabled={validateMutation.isPending}
                          className="px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-medium"
                        >
                          Re-run Compliance Validation
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Compliance Results */}
              <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-5">
                <h4 className="font-semibold text-sm text-slate-900 mb-3">
                  Compliance & Fraud Validation Checks
                </h4>
                {detailInvoice.validation_results.length === 0 ? (
                  <p className="text-xs text-slate-500">
                    Validation has not run yet. Click "Re-run Compliance Validation".
                  </p>
                ) : (
                  <div className="space-y-2">
                    {detailInvoice.validation_results.map((vr) => (
                      <div
                        key={vr.id}
                        className="flex items-start justify-between gap-3 rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-2 text-xs"
                      >
                        <div className="flex items-start gap-2">
                          {vr.result === "pass" && (
                            <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
                          )}
                          {vr.result === "warn" && (
                            <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
                          )}
                          {vr.result === "fail" && (
                            <XCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
                          )}
                          <div>
                            <div className="font-semibold text-slate-800">{vr.check_type}</div>
                            <div className="text-slate-600">{vr.reason}</div>
                          </div>
                        </div>
                        <StatusBadge status={vr.result} />
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* FX Quote Comparison */}
              {canMutate && (
                <div className="bg-white rounded-xl border border-slate-200 shadow-sm p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h4 className="font-semibold text-sm text-slate-900">
                        FX Route Comparison (INR → {detailInvoice.currency || "FX"})
                      </h4>
                      <p className="text-xs text-slate-500">
                        Compare real-time provider quotes with full fee, FX spread, and ETA transparency.
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <select
                        value={strategy}
                        onChange={(e) =>
                          setStrategy(e.target.value as "balanced" | "cheapest" | "fastest")
                        }
                        className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                      >
                        <option value="balanced">Balanced Route</option>
                        <option value="cheapest">Cheapest Route</option>
                        <option value="fastest">Fastest Route</option>
                      </select>
                      <button
                        onClick={() => quoteMutation.mutate()}
                        disabled={
                          quoteMutation.isPending ||
                          !["VALIDATED", "QUOTED", "REJECTED"].includes(detailInvoice.status)
                        }
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-medium disabled:opacity-50"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        {quoteMutation.isPending ? "Fetching..." : "Fetch FX Quotes"}
                      </button>
                    </div>
                  </div>

                  {quotes.length > 0 && (
                    <div className="space-y-3">
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                        {quotes.map((q) => {
                          const isSelected = selectedQuoteId === q.id;
                          return (
                            <div
                              key={q.id}
                              onClick={() => setSelectedQuoteId(q.id)}
                              className={`cursor-pointer rounded-xl border p-4 transition ${
                                isSelected
                                  ? "border-indigo-600 bg-indigo-50/40 ring-2 ring-indigo-500/20"
                                  : "border-slate-200 hover:border-slate-300"
                              }`}
                            >
                              <div className="flex items-center justify-between mb-2">
                                <span className="font-bold text-sm text-slate-900 uppercase">
                                  {q.provider.replace("_", " ")}
                                </span>
                                {q.recommended && (
                                  <span className="text-[11px] bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded-full font-semibold">
                                    Recommended
                                  </span>
                                )}
                              </div>
                              <div className="text-xl font-bold text-slate-900 font-mono">
                                {formatMoney(q.total_cost_minor, q.source_currency)}
                              </div>
                              <div className="text-xs text-slate-500 mt-1 space-y-0.5">
                                <div>
                                  Delivers:{" "}
                                  <span className="font-semibold text-slate-800">
                                    {formatMoney(q.target_amount_minor, q.target_currency)}
                                  </span>
                                </div>
                                <div>
                                  FX Rate: <span className="font-mono">{q.rate}</span> · Spread:{" "}
                                  {q.spread_bps} bps
                                </div>
                                <div>
                                  Provider Fee: {formatMoney(q.fee_minor, q.source_currency)} · ETA:{" "}
                                  {q.estimated_arrival_hours}h
                                </div>
                                <div className="text-emerald-700 font-medium">
                                  Saves {formatMoney(q.savings_vs_bank_minor, q.source_currency)} vs
                                  traditional bank
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>

                      <div className="flex justify-end">
                        <button
                          onClick={() => submitApprovalMutation.mutate()}
                          disabled={!selectedQuoteId || submitApprovalMutation.isPending}
                          className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-medium disabled:opacity-50"
                        >
                          {submitApprovalMutation.isPending
                            ? "Submitting..."
                            : "Submit Selected Route for Checker Approval"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
