import { ReactNode, useState } from "react";
import { ErrorBox } from "../../components/ui";

/** The three ways to sign in, and the question for a new person's name. */
export type Mode = "token" | "email" | "google";
type Common = { busy: boolean; error: string | null };

export function GoogleButton({ busy }: { busy: boolean }) {
  return (
    <button className="primary" disabled={busy} onClick={() => window.location.assign("/api/2.0/auth/google/start")}>
      {busy ? "Signing in…" : "Sign in with Google"}
    </button>
  );
}

export function EmailForm(
  p: Common & { email: string; setEmail: (v: string) => void; onSubmit: () => void; other: ReactNode },
) {
  return (
    <>
      <p>Sign in with your Gmail address.</p>
      <ErrorBox error={p.error} />
      <input
        autoFocus
        type="email"
        placeholder="you@gmail.com"
        value={p.email}
        onChange={(e) => p.setEmail(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && p.email && p.onSubmit()}
        aria-label="email"
      />
      <button className="primary" disabled={!p.email || p.busy} onClick={p.onSubmit}>
        {p.busy ? "Please wait…" : "Sign in"}
      </button>
      <p className="hint">Demo sign-in: the address is not verified, so use it only on a private demo. {p.other}</p>
    </>
  );
}

export function NameForm(p: Common & { start: string; onSubmit: (name: string) => void; onBack: () => void }) {
  const [name, setName] = useState(p.start);
  const ready = name.trim() !== "" && !p.busy;
  return (
    <>
      <p>Welcome! What should we call you?</p>
      <ErrorBox error={p.error} />
      <input
        autoFocus
        placeholder="Your name, e.g. Thanh Phat"
        value={name}
        maxLength={60}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && ready && p.onSubmit(name)}
        aria-label="your name"
      />
      <p className="hint">
        Your files are stored under{" "}
        <code>Users/{name.trim() ? name.trim().toLowerCase().replace(/\s+/g, "_") : "your_name"}</code>. Next time we
        will remember you by your email.
      </p>
      <button className="primary" disabled={!ready} onClick={() => p.onSubmit(name)}>
        {p.busy ? "Please wait…" : "Continue"}
      </button>
      <button className="link" onClick={p.onBack}>
        Use a different email
      </button>
    </>
  );
}

export function TokenForm(p: Common & { onSubmit: (token: string) => void; other: ReactNode }) {
  const [tok, setTok] = useState("");
  return (
    <>
      <p>Sign in with a personal access token.</p>
      <ErrorBox error={p.error} />
      <input
        autoFocus
        type="password"
        placeholder="lbt_…"
        value={tok}
        onChange={(e) => setTok(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && tok && p.onSubmit(tok.trim())}
        aria-label="access token"
      />
      <button className="primary" disabled={!tok || p.busy} onClick={() => p.onSubmit(tok.trim())}>
        {p.busy ? "Signing in…" : "Sign in"}
      </button>
      <p className="hint">
        On the server, the admin token is in <code>&lt;data dir&gt;/admin_token</code>, or run{" "}
        <code>litebricks token --user admin</code>. {p.other}
      </p>
    </>
  );
}
