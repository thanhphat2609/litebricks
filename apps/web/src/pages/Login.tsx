import { useEffect, useState } from "react";
import { api, LoginResult, Me, setToken } from "../api";
import { Logo } from "../components/Icon";
import { errMsg, ErrorBox } from "../components/ui";
import { EmailForm, GoogleButton, Mode, NameForm, TokenForm } from "./login/forms";

/** Google sends the browser back with `#google` or `#error=…`. Read it once and clean the address. */
function fromGoogle(): { back: boolean; error: string | null } {
  const part = new URLSearchParams(window.location.hash.slice(1));
  if (!part.has("google") && !part.has("error")) return { back: false, error: null };
  window.history.replaceState(null, "", window.location.pathname);
  return { back: part.has("google"), error: part.get("error") };
}
const arrival = fromGoogle();

export default function LoginPage({ onLoggedIn }: { onLoggedIn: (me: Me) => void }) {
  const [mode, setMode] = useState<Mode | null>(null);
  const [useToken, setUseToken] = useState(false);
  const [email, setEmail] = useState("");
  const [askName, setAskName] = useState<string | null>(null); // the name to start with
  const [err, setErr] = useState<string | null>(arrival.error);
  const [busy, setBusy] = useState(false);

  const attempt = async (get: () => Promise<string | null>) => {
    setBusy(true);
    setErr(null);
    try {
      const token = await get();
      if (token === null) return;
      setToken(token);
      onLoggedIn(await api.get<Me>("/api/2.0/me"));
    } catch (e) {
      setToken(null);
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  /** A new address gets the question "What should we call you?" first. */
  const signIn = (how: Mode, name?: string) =>
    attempt(async () => {
      const r = await api.post<LoginResult>(`/api/2.0/auth/${how}`, {
        ...(how === "email" ? { email: email.trim() } : {}),
        ...(name ? { name } : {}),
      });
      if (r.status === "NEEDS_NAME") setAskName(r.suggested_name ?? "");
      return r.token ?? null;
    });

  useEffect(() => {
    api
      .get<{ mode: Mode }>("/api/2.0/auth/config")
      .then((c) => {
        setMode(c.mode);
        if (c.mode === "google" && arrival.back) {
          arrival.back = false;
          void signIn("google");
        }
      })
      .catch(() => setMode("token"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (mode === null) return <div className="empty">Loading…</div>;
  const other = (
    <button className="link" onClick={() => setUseToken(!useToken)}>
      {useToken ? "Back" : "Use an access token instead"}
    </button>
  );
  return (
    <div className="login">
      <div className="login-card">
        <div className="brand">
          <Logo size={26} /> LiteBricks
        </div>
        {mode === "token" || useToken ? (
          <TokenForm busy={busy} error={err} onSubmit={(t) => attempt(async () => t)} other={useToken && other} />
        ) : askName !== null ? (
          <NameForm
            start={askName}
            busy={busy}
            error={err}
            onSubmit={(name) => signIn(mode, name)}
            onBack={() => {
              setAskName(null);
              setErr(null);
            }}
          />
        ) : mode === "google" ? (
          <>
            <p>Sign in to your workspace.</p>
            <ErrorBox error={err} />
            <GoogleButton busy={busy} />
            <p className="hint">{other}</p>
          </>
        ) : (
          <EmailForm
            email={email}
            setEmail={setEmail}
            busy={busy}
            error={err}
            onSubmit={() => signIn("email")}
            other={other}
          />
        )}
      </div>
    </div>
  );
}
