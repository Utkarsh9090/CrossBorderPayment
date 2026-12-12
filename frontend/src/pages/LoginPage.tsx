import React, { useState } from "react";
import { ShieldCheck, ArrowRightLeft } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { ApiError } from "../lib/api";

const DEMO_USERS = [
  { email: "maker@borderpay.demo", label: "Maker (Finance Operator)", role: "maker" },
  { email: "checker@borderpay.demo", label: "Checker (Approver)", role: "checker" },
  { email: "admin@borderpay.demo", label: "Admin / CFO", role: "admin" },
  { email: "auditor@borderpay.demo", label: "Auditor (Read-Only)", role: "auditor" },
];

export function LoginPage() {
  const { login } = useAuth();
  const [email, setEmail] = useState("maker@borderpay.demo");
  const [password, setPassword] = useState("BorderPay!2026");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed");
    } finally {
      setLoading(false);
    }
  };

  const quickLogin = async (demoEmail: string) => {
    setEmail(demoEmail);
    setPassword("BorderPay!2026");
    setError(null);
    setLoading(true);
    try {
      await login(demoEmail, "BorderPay!2026");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl border border-slate-200 p-8">
        <div className="flex items-center gap-3 mb-6">
          <div className="h-11 w-11 rounded-xl bg-indigo-600 text-white flex items-center justify-center">
            <ArrowRightLeft className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">BorderPay</h1>
            <p className="text-xs text-slate-500">B2B Cross-Border Payments Automation (Sandbox MVP)</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">Work Email</label>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
              required
            />
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
              required
            />
          </div>

          {error && (
            <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-sm text-rose-700">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white font-medium py-2.5 text-sm transition disabled:opacity-50"
          >
            {loading ? "Signing in..." : "Sign In"}
          </button>
        </form>

        <div className="mt-6 pt-6 border-t border-slate-200">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-500 uppercase tracking-wider mb-3">
            <ShieldCheck className="h-4 w-4 text-indigo-600" />
            Demo Role Quick-Sign-In (Password: BorderPay!2026)
          </div>
          <div className="grid grid-cols-1 gap-2">
            {DEMO_USERS.map((du) => (
              <button
                key={du.email}
                type="button"
                disabled={loading}
                onClick={() => quickLogin(du.email)}
                className="flex items-center justify-between px-3 py-2 rounded-lg border border-slate-200 hover:bg-slate-50 text-left text-xs transition"
              >
                <span className="font-medium text-slate-800">{du.label}</span>
                <span className="font-mono text-slate-500">{du.email}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
