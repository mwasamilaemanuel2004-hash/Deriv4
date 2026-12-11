import { useEffect, useState } from "react";
import { Activity, ArrowRight, ShieldCheck } from "lucide-react";
import { api, type User } from "./api";
import { Dashboard } from "./Dashboard";

interface AuthResponse {
  access_token: string;
  user: User;
}

function AuthPanel({ onLogin }: { onLogin: (data: AuthResponse) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const data = await api<AuthResponse>(`/auth/${mode}`, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      onLogin(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-intro">
        <div className="brand"><span className="brand-mark"><Activity size={20} /></span> DERIV<span>4</span></div>
        <div className="intro-copy">
          <div className="eyebrow"><span className="pulse-dot" /> DERIV TRADING WORKSPACE</div>
          <h1>Trade with clarity.<br /><span>Stay in control.</span></h1>
          <p>One focused workspace for your Deriv account, balance and contract history.</p>
        </div>
        <div className="intro-foot"><ShieldCheck size={16} /> Your Deriv API token is encrypted before it is stored.</div>
      </section>
      <section className="auth-side">
        <form className="auth-card" onSubmit={submit}>
          <div className="mobile-brand brand"><span className="brand-mark"><Activity size={20} /></span> DERIV<span>4</span></div>
          <div className="eyebrow">WELCOME {mode === "login" ? "BACK" : "ABOARD"}</div>
          <h2>{mode === "login" ? "Sign in to your account" : "Create your account"}</h2>
          <p className="muted">Use your Deriv4 login. This is separate from your Deriv account.</p>
          <label>Email address<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" /></label>
          <label>Password<input type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 10 characters" /></label>
          {error && <div className="notice error">{error}</div>}
          <button className="button primary wide" disabled={busy}>{busy ? "Please wait..." : mode === "login" ? "Sign in" : "Create account"} <ArrowRight size={17} /></button>
          <div className="auth-switch">{mode === "login" ? "New to Deriv4?" : "Already registered?"}{" "}
            <button type="button" className="text-button" onClick={() => { setError(""); setMode(mode === "login" ? "register" : "login"); }}>
              {mode === "login" ? "Create an account" : "Sign in"}
            </button>
          </div>
          <div className="auth-disclaimer">Trading involves risk. You can connect a demo account first.</div>
        </form>
      </section>
    </main>
  );
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(Boolean(localStorage.getItem("deriv4_token")));

  useEffect(() => {
    if (!localStorage.getItem("deriv4_token")) return;
    api<User>("/auth/me")
      .then(setUser)
      .catch(() => localStorage.removeItem("deriv4_token"))
      .finally(() => setLoading(false));
  }, []);

  function signIn(data: AuthResponse) {
    localStorage.setItem("deriv4_token", data.access_token);
    setUser(data.user);
  }

  function signOut() {
    localStorage.removeItem("deriv4_token");
    setUser(null);
  }

  if (loading) return <div className="loading-screen"><span className="spinner" /> Loading workspace...</div>;
  return user ? <Dashboard user={user} onLogout={signOut} /> : <AuthPanel onLogin={signIn} />;
}
