import { useState } from "react";
import { api } from "../../api";
import { Confirm, errMsg, ErrorBox, Modal } from "../../components/ui";

/** Who is in a group: add people or other groups, and take them out. */
export default function GroupMembers(p: {
  group: string;
  members: string[];
  everybody: { name: string; kind: string }[];
  onChanged: () => void;
  onClose: () => void;
}) {
  const [who, setWho] = useState("");
  const [leaving, setLeaving] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `/api/2.0/groups/${encodeURIComponent(p.group)}/members`;
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setErr(null);
    try {
      await fn();
      setWho("");
      p.onChanged();
    } catch (e) {
      setErr(errMsg(e));
    }
    setBusy(false);
  };
  if (leaving)
    return (
      <Confirm
        title={`Take ${leaving} out of ${p.group}?`}
        message={`${leaving} loses what is shared only with this group. You can add them again later.`}
        onNo={() => setLeaving(null)}
        onYes={() => {
          setLeaving(null);
          act(() => api.del(`${url}/${encodeURIComponent(leaving)}`));
        }}
      />
    );
  const others = p.everybody.filter((x) => x.name !== p.group && !p.members.includes(x.name));
  return (
    <Modal title={`Members of ${p.group}`} onClose={p.onClose}>
      <ErrorBox error={err} />
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          act(() => api.post(url, { member: who }));
        }}
      >
        <select className="grow" aria-label="new member" value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">{others.length ? "Select a person or group…" : "Everybody is in this group"}</option>
          {others.map((x) => (
            <option key={x.name} value={x.name}>
              {x.name} ({x.kind.toLowerCase()})
            </option>
          ))}
        </select>
        <button className="primary" disabled={!who || busy}>
          Add
        </button>
      </form>
      <table className="plain">
        <tbody>
          {p.members.map((m) => (
            <tr key={m}>
              <td>{m}</td>
              <td className="actions">
                <button className="link danger-text" disabled={busy} onClick={() => setLeaving(m)}>
                  Remove
                </button>
              </td>
            </tr>
          ))}
          {!p.members.length && (
            <tr>
              <td className="muted">Nobody yet. Add the first person above.</td>
            </tr>
          )}
        </tbody>
      </table>
      <p className="hint">
        Share a catalog, schema or table with <strong>{p.group}</strong> once, and everybody in it can use it.
      </p>
    </Modal>
  );
}
