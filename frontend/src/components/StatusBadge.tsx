const STATUS_STYLES: Record<string, string> = {
  PAID: "bg-emerald-100 text-emerald-800 border-emerald-200",
  DELIVERED: "bg-emerald-100 text-emerald-800 border-emerald-200",
  APPROVED: "bg-emerald-100 text-emerald-800 border-emerald-200",
  approved: "bg-emerald-100 text-emerald-800 border-emerald-200",
  pass: "bg-emerald-100 text-emerald-800 border-emerald-200",
  matched: "bg-emerald-100 text-emerald-800 border-emerald-200",
  VALIDATED: "bg-sky-100 text-sky-800 border-sky-200",
  QUOTED: "bg-indigo-100 text-indigo-800 border-indigo-200",
  SUBMITTED: "bg-sky-100 text-sky-800 border-sky-200",
  PROCESSING: "bg-indigo-100 text-indigo-800 border-indigo-200",
  SENT: "bg-blue-100 text-blue-800 border-blue-200",
  PENDING_APPROVAL: "bg-amber-100 text-amber-800 border-amber-200",
  pending: "bg-amber-100 text-amber-800 border-amber-200",
  NEEDS_REVIEW: "bg-amber-100 text-amber-800 border-amber-200",
  warn: "bg-amber-100 text-amber-800 border-amber-200",
  unmatched: "bg-amber-100 text-amber-800 border-amber-200",
  PAYMENT_IN_PROGRESS: "bg-violet-100 text-violet-800 border-violet-200",
  CREATED: "bg-slate-100 text-slate-700 border-slate-200",
  UPLOADED: "bg-slate-100 text-slate-700 border-slate-200",
  EXTRACTING: "bg-slate-100 text-slate-700 border-slate-200",
  REJECTED: "bg-rose-100 text-rose-800 border-rose-200",
  rejected: "bg-rose-100 text-rose-800 border-rose-200",
  FAILED: "bg-rose-100 text-rose-800 border-rose-200",
  PAYMENT_FAILED: "bg-rose-100 text-rose-800 border-rose-200",
  RETURNED: "bg-rose-100 text-rose-800 border-rose-200",
  CANCELLED: "bg-slate-200 text-slate-700 border-slate-300",
  fail: "bg-rose-100 text-rose-800 border-rose-200",
  exception: "bg-rose-100 text-rose-800 border-rose-200",
  expired: "bg-slate-200 text-slate-700 border-slate-300",
};

export function StatusBadge({ status }: { status: string }) {
  const cls = STATUS_STYLES[status] || "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium border ${cls}`}>
      {status}
    </span>
  );
}
