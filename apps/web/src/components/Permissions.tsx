import { useState } from "react";
import { api, Grant } from "../api";
import { errMsg, ErrorBox, fmtTime, Spinner, useAsync } from "./ui";

// Mirrors catalog/permissions.py VALID_PRIVILEGES.
const VALID: Record<string, string[]> = {
  catalog: [
    "USE CATALOG",
    "USE SCHEMA",
    "CREATE SCHEMA",
    "CREATE TABLE",
    "CREATE VOLUME",
    "SELECT",
    "MODIFY",
    "READ VOLUME",
    "WRITE VOLUME",
    "ALL PRIVILEGES",
  ],
  schema: [
    "USE SCHEMA",
    "CREATE TABLE",
    "CREATE VOLUME",
    "SELECT",
    "MODIFY",
    "READ VOLUME",
    "WRITE VOLUME",
    "ALL PRIVILEGES",
  ],
  table: ["SELECT", "MODIFY", "ALL PRIVILEGES"],
  volume: ["READ VOLUME", "WRITE VOLUME", "ALL PRIVILEGES"],
  connection: ["USE CONNECTION", "ALL PRIVILEGES"],
};

export default function Permissions({
  type,
  name,
}: {
  type: "catalog" | "schema" | "table" | "volume" | "connection";
  name: string;
}) {
  const grants = useAsync(
    () => api.get<{ privilege_assignments: Grant[] }>(`/api/2.1/unity-catalog/permissions/${type}/${name}`),
    [type, name],
  );
  const principals = useAsync(
    () => api.get<{ principals: { name: string; kind: string }[] }>("/api/2.0/principals"),
    [],
  );
  const [who, setWho] = useState("");
  const [write, setWrite] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const change = async (principal: string, add: string[], remove: string[]) => {
    setBusy(true);
    setErr(null);
    try {
      await api.patch(`/api/2.1/unity-catalog/permissions/${type}/${name}`, { changes: [{ principal, add, remove }] });
      setPicked([]);
      grants.reload();
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const share = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.post(`/api/2.1/unity-catalog/permissions/${type}/${name}/share`, { principal: who, write });
      grants.reload();
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const people = (
    <select value={who} onChange={(e) => setWho(e.target.value)} aria-label="principal">
      <option value="">Select a person or group…</option>
      <option value="account users">account users (everyone)</option>
      {(principals.data?.principals ?? []).map((p) => (
        <option key={p.name} value={p.name}>
          {p.name} ({p.kind.toLowerCase()})
        </option>
      ))}
    </select>
  );

  const list = grants.data?.privilege_assignments ?? [];
  return (
    <div>
      <ErrorBox error={grants.error ?? err} />
      {grants.loading && !grants.data ? (
        <Spinner />
      ) : (
        <table className="plain">
          <thead>
            <tr>
              <th>Principal</th>
              <th>Privilege</th>
              <th>Granted by</th>
              <th>When</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {list.map((g) => (
              <tr key={g.principal + g.privilege}>
                <td>{g.principal}</td>
                <td>
                  <code>{g.privilege}</code>
                </td>
                <td>{g.granted_by}</td>
                <td>{fmtTime(g.granted_at)}</td>
                <td>
                  <button
                    className="link danger-text"
                    disabled={busy}
                    onClick={() => change(g.principal, [], [g.privilege])}
                  >
                    Revoke
                  </button>
                </td>
              </tr>
            ))}
            {!list.length && (
              <tr>
                <td colSpan={5} className="muted">
                  No explicit grants. Admins and owners always have access.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
      {type !== "connection" && (
        <>
          <h4>Share</h4>
          <div className="row wrap share">
            {people}
            <select
              value={write ? "write" : "read"}
              onChange={(e) => setWrite(e.target.value === "write")}
              aria-label="access"
            >
              <option value="read">can read</option>
              <option value="write">can read and change</option>
            </select>
            <button className="primary" disabled={!who || busy} onClick={share}>
              Share
            </button>
          </div>
        </>
      )}
      <h4>{type === "connection" ? "Grant access" : "Or grant single privileges"}</h4>
      <div className="row wrap">
        {people}
        <div className="checks">
          {VALID[type].map((p) => (
            <label key={p}>
              <input
                type="checkbox"
                checked={picked.includes(p)}
                onChange={(e) => setPicked((s) => (e.target.checked ? [...s, p] : s.filter((x) => x !== p)))}
              />{" "}
              {p}
            </label>
          ))}
        </div>
        <button className="primary" disabled={!who || !picked.length || busy} onClick={() => change(who, picked, [])}>
          Grant
        </button>
      </div>
      <p className="hint">
        Reading a table needs <code>USE CATALOG</code>, <code>USE SCHEMA</code> and <code>SELECT</code> (inherited
        downward). Share grants all three.
      </p>
    </div>
  );
}
