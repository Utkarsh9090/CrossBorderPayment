import { useState } from "react";
import {
  ArrowRightLeft,
  BookOpen,
  Building2,
  CheckSquare,
  FileText,
  LayoutDashboard,
  LogOut,
  Send,
  ShieldCheck,
} from "lucide-react";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuditLogPage } from "./pages/AuditLogPage";
import { DashboardPage } from "./pages/DashboardPage";
import { InvoicesPage } from "./pages/InvoicesPage";
import { LedgerReconciliationPage } from "./pages/LedgerReconciliationPage";
import { LoginPage } from "./pages/LoginPage";
import { PaymentsPage } from "./pages/PaymentsPage";
import { VendorsPage } from "./pages/VendorsPage";

function AppShell() {
  const { user, organization, logout } = useAuth();
  const [tab, setTab] = useState("dashboard");

  if (!user) {
    return <LoginPage />;
  }

  const navItems = [
    { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
    { id: "invoices", label: "Invoices & FX", icon: FileText },
    { id: "approvals", label: "Approvals", icon: CheckSquare },
    { id: "payments", label: "Payments", icon: Send },
    { id: "vendors", label: "Vendors", icon: Building2 },
    { id: "ledger", label: "Ledger & Rec", icon: BookOpen },
    ...(user.role === "auditor" || user.role === "admin"
      ? [{ id: "audit", label: "Audit Log", icon: ShieldCheck }]
      : []),
  ];

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-slate-50">
      <aside className="w-full md:w-64 bg-slate-950 text-slate-200 flex flex-col shrink-0">
        <div className="p-5 border-b border-slate-800 flex items-center gap-3">
          <div className="h-9 w-9 rounded-lg bg-indigo-600 text-white flex items-center justify-center">
            <ArrowRightLeft className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="font-bold text-white text-sm">BorderPay</div>
            <div className="text-[11px] text-slate-400 truncate">
              {organization?.name || "Sandbox Organization"}
            </div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setTab(item.id)}
                className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition ${
                  active
                    ? "bg-indigo-600 text-white"
                    : "text-slate-300 hover:bg-slate-900 hover:text-white"
                }`}
              >
                <Icon className="h-4 w-4" />
                {item.label}
              </button>
            );
          })}
        </nav>

        <div className="p-4 border-t border-slate-800 space-y-3">
          <div className="text-xs">
            <div className="font-semibold text-white truncate">{user.full_name || user.email}</div>
            <div className="text-slate-400 flex items-center justify-between mt-0.5">
              <span>Role: {user.role.toUpperCase()}</span>
              <span>Base: {organization?.base_currency || "INR"}</span>
            </div>
          </div>
          <button
            onClick={logout}
            className="w-full flex items-center justify-center gap-2 px-3 py-1.5 rounded-lg border border-slate-700 hover:bg-slate-900 text-xs text-slate-300"
          >
            <LogOut className="h-3.5 w-3.5" />
            Switch Role / Sign Out
          </button>
        </div>
      </aside>

      <main className="flex-1 p-6 md:p-8 max-w-7xl w-full mx-auto">
        {tab === "dashboard" && <DashboardPage onNavigate={setTab} />}
        {tab === "invoices" && <InvoicesPage onPaymentCreated={() => setTab("payments")} />}
        {tab === "approvals" && <ApprovalsPage />}
        {tab === "payments" && <PaymentsPage />}
        {tab === "vendors" && <VendorsPage />}
        {tab === "ledger" && <LedgerReconciliationPage />}
        {tab === "audit" && <AuditLogPage />}
      </main>
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <AppShell />
    </AuthProvider>
  );
}
