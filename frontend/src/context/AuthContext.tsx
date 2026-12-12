import React, { createContext, useContext, useEffect, useState } from "react";
import { apiRequest } from "../lib/api";
import type { Organization, TokenResponse, User } from "../types/api";

interface AuthState {
  user: User | null;
  organization: Organization | null;
  accessToken: string | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(() => {
    const raw = localStorage.getItem("borderpay_user");
    return raw ? (JSON.parse(raw) as User) : null;
  });
  const [organization, setOrganization] = useState<Organization | null>(() => {
    const raw = localStorage.getItem("borderpay_org");
    return raw ? (JSON.parse(raw) as Organization) : null;
  });
  const [accessToken, setAccessToken] = useState<string | null>(() =>
    localStorage.getItem("borderpay_access_token"),
  );

  useEffect(() => {
    if (!accessToken) return;
    apiRequest<User>("/auth/me")
      .then((u) => {
        setUser(u);
        localStorage.setItem("borderpay_user", JSON.stringify(u));
      })
      .catch(() => {
        logout();
      });
  }, [accessToken]);

  const login = async (email: string, password: string) => {
    const res = await apiRequest<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    localStorage.setItem("borderpay_access_token", res.access_token);
    localStorage.setItem("borderpay_refresh_token", res.refresh_token);
    localStorage.setItem("borderpay_user", JSON.stringify(res.user));
    localStorage.setItem("borderpay_org", JSON.stringify(res.organization));
    setAccessToken(res.access_token);
    setUser(res.user);
    setOrganization(res.organization);
  };

  const logout = () => {
    localStorage.removeItem("borderpay_access_token");
    localStorage.removeItem("borderpay_refresh_token");
    localStorage.removeItem("borderpay_user");
    localStorage.removeItem("borderpay_org");
    setAccessToken(null);
    setUser(null);
    setOrganization(null);
  };

  return (
    <AuthContext.Provider value={{ user, organization, accessToken, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
