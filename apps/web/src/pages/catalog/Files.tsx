import { useState } from "react";
import { api } from "../../api";
import { errMsg, ErrorBox } from "../../components/ui";

/** The number of files of a table, and a button to join them when many are small. */
export default function Files({
  name,
  total,
  small,
  onDone,
}: {
  name: string;
  total?: number;
  small: number;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const compact = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.post(`/api/2.1/unity-catalog/tables/${name}/optimize`);
      onDone();
    } catch (e) {
      setErr(errMsg(e));
    }
    setBusy(false);
  };
  return (
    <>
      {total ?? "—"}
      {small > 0 && (
        <button className="small" onClick={compact} disabled={busy} title="Fewer, larger files are faster to read">
          {busy ? "Joining…" : "Join small files"}
        </button>
      )}
      <ErrorBox error={err} />
    </>
  );
}
