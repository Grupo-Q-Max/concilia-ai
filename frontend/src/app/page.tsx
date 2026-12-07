"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import LoginView from "@/components/LoginView";
import { clearStoredAuth, getMe, getStoredAuthToken, type AuthUser } from "@/lib/api";

function SessionLoading() {
  return (
    <div role="status" className="min-h-screen bg-slate-900 flex flex-col items-center justify-center gap-3">
      <Loader2 className="w-8 h-8 animate-spin text-blue-500" aria-hidden="true" />
      <p className="text-xs text-slate-400 font-medium">Carregando sessão…</p>
    </div>
  );
}

const Workspace = dynamic(() => import("@/components/Workspace"), { loading: SessionLoading, ssr: false });

export default function Home() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);

  function logout() {
    clearStoredAuth();
    setUser(null);
  }

  useEffect(() => {
    let active = true;
    async function restoreSession() {
      try {
        if (getStoredAuthToken()) {
          const current = await getMe();
          if (active) setUser(current);
        }
      } catch {
        if (active) logout();
      } finally {
        if (active) setCheckingSession(false);
      }
    }

    window.addEventListener("concilia-auth-expired", logout);
    void restoreSession();
    return () => {
      active = false;
      window.removeEventListener("concilia-auth-expired", logout);
    };
  }, []);

  if (checkingSession) return <SessionLoading />;
  if (!user) return <LoginView onLoginSuccess={setUser} />;
  return <Workspace key={user.id} currentUser={user} onLogout={logout} />;
}
