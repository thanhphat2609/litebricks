import { useState } from "react";
import { api } from "../../api";
import { errMsg, ErrorBox, Modal } from "../../components/ui";
import { Conn, TypeInfo } from "./types";

export default function ConnectionForm({
  types,
  isAdmin,
  existing,
  onClose,
  onSaved,
}: {
  types: TypeInfo[];
  isAdmin: boolean;
  existing: Conn | null;
  onClose: () => void;
  onSaved: (name: string) => void;
}) {
  const [name, setName] = useState(existing?.name ?? "");
  const [type, setType] = useState(existing?.connection_type ?? "mysql");
  const o = existing?.options ?? {};
  const [host, setHost] = useState<string>(o.host ?? "");
  const [port, setPort] = useState<string>(o.port != null ? String(o.port) : "");
  const [database, setDatabase] = useState<string>(o.database ?? "");
  const [user, setUser] = useState<string>(o.user ?? "");
  const [path, setPath] = useState<string>(o.path ?? "");
  const [password, setPassword] = useState("");
  const [comment, setComment] = useState(existing?.comment ?? "");
  const [encrypt, setEncrypt] = useState<boolean>(o.encrypt ?? true);
  const [trust, setTrust] = useState<boolean>(o.trust_server_certificate ?? false);
  const [sslmode, setSslmode] = useState<string>(o.sslmode ?? "");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const info = types.find((t) => t.type === type)!;
  const available = types.filter((t) => t.type !== "sqlite" || isAdmin);

  const save = async () => {
    setBusy(true);
    setErr(null);
    const options: Record<string, unknown> =
      type === "sqlite" ? { path } : { host, port: port ? Number(port) : info.port, database, user };
    if (type === "sqlserver") {
      options.encrypt = encrypt;
      options.trust_server_certificate = trust;
    }
    if (type === "postgres" && sslmode) options.sslmode = sslmode;
    try {
      if (existing) {
        await api.patch(`/api/2.1/unity-catalog/connections/${existing.name}`, {
          options,
          comment,
          ...(password ? { password } : {}),
        });
        onSaved(existing.name);
      } else {
        const r = await api.post<Conn>("/api/2.1/unity-catalog/connections", {
          name,
          connection_type: type,
          options,
          password: password || null,
          comment: comment || null,
        });
        onSaved(r.name);
      }
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal wide title={existing ? `Edit connection: ${existing.name}` : "Create connection"} onClose={onClose}>
      <ErrorBox error={err} />
      <div className="row wrap">
        <label className="field grow">
          Name
          <input
            autoFocus={!existing}
            disabled={!!existing}
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="sales_mysql"
          />
        </label>
        <label className="field">
          Type
          <select
            value={type}
            disabled={!!existing}
            onChange={(e) => {
              setType(e.target.value);
              setPort("");
            }}
          >
            {available.map((t) => (
              <option key={t.type} value={t.type}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {type === "sqlite" ? (
        <label className="field">
          File path on the server
          <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\data\app.db" />
        </label>
      ) : (
        <>
          <div className="row wrap">
            <label className="field grow">
              Host
              <input value={host} onChange={(e) => setHost(e.target.value)} placeholder="db.example.com" />
            </label>
            <label className="field sm">
              Port
              <input
                type="number"
                value={port}
                onChange={(e) => setPort(e.target.value)}
                placeholder={String(info.port ?? "")}
              />
            </label>
          </div>
          <label className="field">
            Database
            <input value={database} onChange={(e) => setDatabase(e.target.value)} />
          </label>
          <div className="row wrap">
            <label className="field grow">
              User
              <input value={user} autoComplete="off" onChange={(e) => setUser(e.target.value)} />
            </label>
            <label className="field grow">
              Password{existing ? " (leave blank to keep)" : ""}
              <input
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
          </div>
          {type === "sqlserver" && (
            <div className="row">
              <label className="check">
                <input type="checkbox" checked={encrypt} onChange={(e) => setEncrypt(e.target.checked)} /> Encrypt
                connection
              </label>
              <label className="check">
                <input type="checkbox" checked={trust} onChange={(e) => setTrust(e.target.checked)} /> Trust server
                certificate
              </label>
            </div>
          )}
          {type === "postgres" && (
            <label className="field sm">
              SSL mode
              <select value={sslmode} onChange={(e) => setSslmode(e.target.value)}>
                <option value="">default</option>
                {["disable", "prefer", "require", "verify-ca", "verify-full"].map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
            </label>
          )}
        </>
      )}
      <label className="field">
        Comment (optional)
        <input value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <p className="hint">
        Use a database account with the minimum rights you need (read-only if you only pull data). The password is
        encrypted at rest and is never returned by the API.
      </p>
      <div className="row end">
        <button onClick={onClose}>Cancel</button>
        <button
          className="primary"
          disabled={busy || !name || (type === "sqlite" ? !path : !host || !database || !user)}
          onClick={save}
        >
          {existing ? "Save" : "Create"}
        </button>
      </div>
    </Modal>
  );
}
