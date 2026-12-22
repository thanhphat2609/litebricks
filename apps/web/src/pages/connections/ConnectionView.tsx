import { useState } from "react";
import { api } from "../../api";
import Icon from "../../components/Icon";
import Permissions from "../../components/Permissions";
import { Badge, Confirm, errMsg, ErrorBox, fmtTime, KeyValues, Spinner, Tabs } from "../../components/ui";
import { Conn } from "./types";

export default function ConnectionView({
  conn,
  onEdit,
  onDeleted,
}: {
  conn: Conn;
  onEdit: () => void;
  onDeleted: () => void;
}) {
  const [tab, setTab] = useState("Overview");
  const [test, setTest] = useState<null | "running" | { ok: boolean; message: string; latency_ms?: number }>(null);
  const [del, setDel] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const o = conn.options;
  const runTest = async () => {
    setTest("running");
    try {
      setTest(await api.post(`/api/2.1/unity-catalog/connections/${conn.name}/test`));
    } catch (e) {
      setTest({ ok: false, message: errMsg(e) });
    }
  };
  const remove = async () => {
    try {
      await api.del(`/api/2.1/unity-catalog/connections/${conn.name}`);
      onDeleted();
    } catch (e) {
      setErr(errMsg(e));
      setDel(false);
    }
  };
  const snippet = "SELECT * FROM some_table LIMIT 100";
  return (
    <div className="detail">
      <header className="detail-head">
        <h2>
          <Icon name="connection" size={20} /> {conn.name} <Badge status={conn.connection_type.toUpperCase()} />
        </h2>
        <div className="row">
          <button className="primary" onClick={runTest} disabled={test === "running"}>
            {test === "running" ? (
              <>
                <Spinner /> Testing…
              </>
            ) : (
              "Test connection"
            )}
          </button>
          <button onClick={onEdit}>Edit</button>
          <button className="danger" onClick={() => setDel(true)}>
            Delete
          </button>
        </div>
      </header>
      <ErrorBox error={err} />
      {test && test !== "running" && (
        <div className={test.ok ? "notice" : "error-box"} role="status">
          <Icon name={test.ok ? "check" : "x"} size={16} />
          <span>
            {test.ok ? `${test.message}${test.latency_ms != null ? ` (${test.latency_ms} ms)` : ""}` : test.message}
          </span>
        </div>
      )}
      <Tabs tabs={["Overview", "Use in a notebook", "Permissions"]} active={tab} onChange={setTab} />
      {tab === "Overview" && (
        <KeyValues
          items={[
            ["Type", conn.connection_type],
            ["Host", o.host ?? o.path],
            ["Port", o.port],
            ["Database", o.database],
            ["User", o.user],
            ["Password", conn.password_set ? "•••••••• (encrypted)" : "not set"],
            ...Object.entries(o)
              .filter(([k]) => ["encrypt", "trust_server_certificate", "sslmode"].includes(k))
              .map(([k, v]) => [k, String(v)] as [string, string]),
            ["Owner", conn.owner],
            ["Comment", conn.comment],
            ["Updated", fmtTime(conn.updated_at)],
          ]}
        />
      )}
      {tab === "Use in a notebook" && (
        <>
          <ol className="steps">
            <li>
              Add a <strong>SQL</strong> cell and choose <code>{conn.name}</code> in the list at its top.
            </li>
            <li>
              Write a query in the language of that database:<pre className="code">{snippet}</pre>
            </li>
            <li>
              Give the cell a <strong>result name</strong>, for example <code>orders</code>. Later SQL cells can read it
              as a table, and Python cells as a Polars frame.
            </li>
          </ol>
          <p className="hint">
            Needs <code>USE CONNECTION</code> on this connection. Jobs run as their owner, so the job owner needs that
            privilege.
          </p>
        </>
      )}
      {tab === "Permissions" && <Permissions type="connection" name={conn.name} />}
      {del && (
        <Confirm
          danger
          title="Delete connection"
          message={`Delete connection "${conn.name}"? Jobs that use it will fail until it is recreated.`}
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
    </div>
  );
}
