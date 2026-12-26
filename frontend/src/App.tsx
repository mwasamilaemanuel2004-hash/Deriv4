import { useEffect, useState } from "react";
import { Activity, ArrowRight, ShieldCheck } from "lucide-react";
import { api, type User } from "./api";
import { Dashboard } from "./Dashboard";

interface AuthResponse {
  access_token: string | null;
  user: User | null;
  mfa_required?: boolean;
  challenge_token?: string | null;
  expires_in?: number | null;
}

interface ChallengeResponse {
  access_token: string;
  user: User;
  method: string;
}

function AuthPanel({ onLogin }: { onLogin: (data: { access_token: string; user: User }) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const data = await api<AuthResponse>(`/auth/${mode}`, {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      if (data.mfa_required && data.challenge_token) {
        setChallenge(data.challenge_token);
        setCode("");
        return;
      }
      if (data.access_token && data.user) {
        onLogin({ access_token: data.access_token, user: data.user });
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  async function verify(event: React.FormEvent) {
    event.preventDefault();
    if (!challenge) return;
    setError("");
    setBusy(true);
    try {
      const data = await api<ChallengeResponse>("/auth/mfa/challenge", {
        method: "POST",
        body: JSON.stringify({ challenge_token: challenge, code }),
      });
      onLogin({ access_token: data.access_token, user: data.user });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "That code was not accepted.");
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
        <div className="auth-card">
          <div className="mobile-brand brand"><span className="brand-mark"><Activity size={20} /></span> DERIV<span>4</span></div>
          {challenge ? (
            <form onSubmit={verify}>
              <div className="eyebrow">SECOND FACTOR</div>
              <h2>Enter your code</h2>
              <p className="muted">
                Use the six-digit code from your authenticator, or one of your recovery codes.
              </p>
              <label>
                Code
                <input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={20}
                  value={code}
                  onChange={(event) => setCode(event.target.value.trim())}
                  placeholder="123456"
                />
              </label>
              {error && <div className="notice error">{error}</div>}
              <button className="button primary wide" aria-busy={busy} disabled={busy || code.length < 6}>
                {busy ? "Checking..." : "Verify"} <ArrowRight size={17} />
              </button>
              <div className="auth-switch">
                <button
                  type="button"
                  className="text-button"
                  onClick={() => {
                    setChallenge(null);
                    setCode("");
                    setError("");
                  }}
                >
                  Back to sign in
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={submit}>
              <div className="eyebrow">WELCOME {mode === "login" ? "BACK" : "ABOARD"}</div>
              <h2>{mode === "login" ? "Sign in to your account" : "Create your account"}</h2>
              <p className="muted">Use your Deriv4 login. This is separate from your Deriv account.</p>
              <label>Email address<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" /></label>
              <label>Password<input type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 10 characters" /></label>
              {error && <div className="notice error">{error}</div>}
              <button className="button primary wide" aria-busy={busy} disabled={busy}>{busy ? "Please wait..." : mode === "login" ? "Sign in" : "Create account"} <ArrowRight size={17} /></button>
              <div className="auth-switch">{mode === "login" ? "New to Deriv4?" : "Already registered?"}{" "}
                <button type="button" className="text-button" onClick={() => { setError(""); setMode(mode === "login" ? "register" : "login"); }}>
                  {mode === "login" ? "Create an account" : "Sign in"}
                </button>
              </div>
              <div className="auth-disclaimer">Trading involves risk. You can connect a demo account first.</div>
            </form>
          )}
        </div>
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

  function signIn(data: { access_token: string; user: User }) {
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
