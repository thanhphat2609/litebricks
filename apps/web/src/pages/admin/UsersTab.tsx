import { useState } from "react";
import { api } from "../../api";
import { errMsg, ErrorBox, fmtTime, Time, useAsync } from "../../components/ui";
import GroupMembers from "./GroupMembers";

interface Principal {
  name: string;
  kind: string;
  is_admin: number;
  created_at: string;
}
interface Group {
  name: string;
  members: string[];
}
interface Audit {
  id: number;
  ts: string;
  principal: string;
  action: string;
  securable: string | null;
  status: string;
}

/** Admin: who can sign in, the groups with their members, and what happened last. */
export default function UsersTab() {
  const people = useAsync(() => api.get<{ principals: Principal[] }>("/api/2.0/principals"), []);
  const audit = useAsync(() => api.get<{ events: Audit[] }>("/api/2.0/audit", { limit: 100 }), []);
  const groups = useAsync(() => api.get<{ groups: Group[] }>("/api/2.0/groups"), []);
  const [open, setOpen] = useState<string | null>(null); // the group whose members are shown
  const members = (g: string) => groups.data?.groups.find((x) => x.name === g)?.members ?? [];
  const [name, setName] = useState("");
  const [admin, setAdmin] = useState(false);
  const [group, setGroup] = useState("");
  const [minted, setMinted] = useState<{ user: string; token: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try {
      await fn();
      people.reload();
      groups.reload();
      audit.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  return (
    <>
      <ErrorBox error={err ?? people.error ?? groups.error} />
      {minted && (
        <div className="notice">
          <strong>Token for {minted.user}</strong> — copy it now, it is shown only once:
          <pre className="code">{minted.token}</pre>
          <button onClick={() => navigator.clipboard?.writeText(minted.token)}>Copy</button>{" "}
          <button onClick={() => setMinted(null)}>Dismiss</button>
        </div>
      )}
      <h3>Users &amp; groups</h3>
      <div className="row wrap">
        <input
          placeholder="new user (e.g. alice or alice@corp.com)"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <label className="check">
          <input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} /> admin
        </label>
        <button
          className="primary"
          disabled={!name}
          onClick={() =>
            act(async () => {
              await api.post("/api/2.0/users", { name, is_admin: admin });
              setName("");
            })
          }
        >
          Create user
        </button>
        <span className="sep" />
        <input placeholder="new group" value={group} onChange={(e) => setGroup(e.target.value)} />
        <button
          disabled={!group}
          onClick={() =>
            act(async () => {
              const g = await api.post<{ name: string }>("/api/2.0/groups", { name: group });
              setGroup("");
              setOpen(g.name);
            })
          }
        >
          Create group
        </button>
      </div>
      <table className="plain">
        <thead>
          <tr>
            <th>Name</th>
            <th>Kind</th>
            <th>Members</th>
            <th>Admin</th>
            <th>Created</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {(people.data?.principals ?? []).map((p) => (
            <tr key={p.name}>
              <td>{p.name}</td>
              <td>{p.kind.toLowerCase()}</td>
              <td>{p.kind === "GROUP" && (members(p.name).join(", ") || <span className="muted">nobody yet</span>)}</td>
              <td>{p.is_admin ? "yes" : ""}</td>
              <td>
                <Time at={p.created_at} />
              </td>
              <td className="actions">
                {p.kind === "GROUP" && (
                  <button className="link" onClick={() => setOpen(p.name)}>
                    Change members
                  </button>
                )}
                {p.kind === "USER" && (
                  <button
                    className="link"
                    onClick={() =>
                      act(async () => {
                        const r = await api.post<{ token: string }>("/api/2.0/tokens", {
                          user: p.name,
                          comment: "created in UI",
                        });
                        setMinted({ user: p.name, token: r.token });
                      })
                    }
                  >
                    Create token
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {open && (
        <GroupMembers
          group={open}
          members={members(open)}
          everybody={people.data?.principals ?? []}
          onChanged={() => act(async () => {})}
          onClose={() => setOpen(null)}
        />
      )}
      <h3>Audit log</h3>
      <table className="plain">
        <thead>
          <tr>
            <th>Time</th>
            <th>User</th>
            <th>Action</th>
            <th>Object</th>
            <th>Status</th>
          </tr>
        </thead>
        <tbody>
          {(audit.data?.events ?? []).map((a) => (
            <tr key={a.id}>
              <td className="nowrap">{fmtTime(a.ts)}</td>
              <td>{a.principal}</td>
              <td>{a.action}</td>
              <td>{a.securable}</td>
              <td>{a.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
