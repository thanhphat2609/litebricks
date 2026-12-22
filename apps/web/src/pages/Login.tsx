import { useEffect, useState } from "react";
import { api, ApiError, EmailLoginResult, Me, setToken } from "../api";
import { Logo } from "../components/Icon";
import { errMsg, ErrorBox } from "../components/ui";

export default function LoginPage({ onLoggedIn }: { onLoggedIn: (me: Me) => void }) {
  const [mode, setMode] = useState<"token" | "email" | null>(null);
  const [useToken, setUseToken] = useState(false);
  const [tok, setTok] = useState("");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [needsName, setNeedsName] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .get<{ mode: "token" | "email" }>("/api/2.0/auth/config")
      .then((c) => setMode(c.mode))
      .catch(() => setMode("token"));
  }, []);

  const finish = async () => {
    onLoggedIn(await api.get<Me>("/api/2.0/me"));
  };
  const submitToken = async () => {
    setBusy(true);
    setErr(null);
    setToken(tok.trim());
    try {
      await finish();
    } catch (e) {
      setToken(null);
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const submitEmail = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.post<EmailLoginResult>("/api/2.0/auth/email", {
        email: email.trim(),
        ...(needsName ? { name } : {}),
      });
      if (r.status === "NEEDS_NAME") {
        setNeedsName(true);
        return;
      }
      setToken(r.token ?? null);
      await finish();
    } catch (e) {
      setToken(null);
      setErr(e instanceof ApiError && e.code === "NAME_TAKEN" ? e.message : errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  if (mode === null) return <div className="empty">Loading…</div>;
  const emailForm = mode === "email" && !useToken;
  return (
    <div className="login">
      <div className="login-card">
        <div className="brand">
          <Logo size={26} /> LiteBricks
        </div>
        {emailForm ? (
          <>
            <p>{needsName ? "Welcome! What should we call you?" : "Sign in with your Gmail address."}</p>
            <ErrorBox error={err} />
            <input
              autoFocus={!needsName}
              type="email"
              placeholder="you@gmail.com"
              value={email}
              disabled={needsName}
              onChange={(e) => setEmail(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && email && !needsName && submitEmail()}
              aria-label="email"
            />
            {needsName && (
              <>
                <input
                  autoFocus
                  placeholder="Your name, e.g. Thanh Phat"
                  value={name}
                  maxLength={60}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && name.trim() && submitEmail()}
                  aria-label="your name"
                />
                <p className="hint">
                  Your files are stored under{" "}
                  <code>Users/{name.trim() ? name.trim().toLowerCase().replace(/\s+/g, "_") : "your_name"}</code>. Next
                  time we will remember you by your email.
                </p>
              </>
            )}
            <button className="primary" disabled={!email || busy || (needsName && !name.trim())} onClick={submitEmail}>
              {busy ? "Please wait…" : needsName ? "Continue" : "Sign in"}
            </button>
            {needsName && (
              <button
                className="link"
                onClick={() => {
                  setNeedsName(false);
                  setErr(null);
                }}
              >
                Use a different email
              </button>
            )}
            <p className="hint">
              Demo sign-in: the address is not verified, so use it only on a private demo.{" "}
              <button className="link" onClick={() => setUseToken(true)}>
                Use an access token instead
              </button>
            </p>
          </>
        ) : (
          <>
            <p>Sign in with a personal access token.</p>
            <ErrorBox error={err} />
            <input
              autoFocus
              type="password"
              placeholder="lbt_…"
              value={tok}
              onChange={(e) => setTok(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && tok && submitToken()}
              aria-label="access token"
            />
            <button className="primary" disabled={!tok || busy} onClick={submitToken}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
            <p className="hint">
              On the server, the admin token is in <code>&lt;data dir&gt;/admin_token</code>, or run{" "}
              <code>litebricks token --user admin</code>.
              {mode === "email" && (
                <>
                  {" "}
                  <button className="link" onClick={() => setUseToken(false)}>
                    Back to email sign-in
                  </button>
                </>
              )}
            </p>
          </>
        )}
      </div>
    </div>
  );
}
