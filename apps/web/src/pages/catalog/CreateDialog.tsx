import { useState } from "react";
import { api } from "../../api";
import { Selection } from "../../components/CatalogTree";
import { errMsg, ErrorBox, Modal } from "../../components/ui";

export default function CreateDialog({
  kind,
  parent,
  onClose,
  onDone,
}: {
  kind: "catalog" | "schema" | "volume";
  parent?: string;
  onClose: () => void;
  onDone: (s?: Selection) => void;
}) {
  const [name, setName] = useState("");
  const [comment, setComment] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      if (kind === "catalog") {
        await api.post("/api/2.1/unity-catalog/catalogs", { name, comment: comment || null });
        onDone({ kind: "catalog", name: name.toLowerCase() });
      } else if (kind === "schema") {
        await api.post("/api/2.1/unity-catalog/schemas", { catalog_name: parent, name, comment: comment || null });
        onDone({ kind: "schema", name: `${parent}.${name.toLowerCase()}` });
      } else {
        await api.post("/api/2.1/unity-catalog/volumes", { name: `${parent}.${name}`, comment: comment || null });
        onDone({ kind: "volume", name: `${parent}.${name.toLowerCase()}` });
      }
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={`Create ${kind}${parent ? ` in ${parent}` : ""}`} onClose={onClose}>
      <ErrorBox error={err} />
      <label className="field">
        Name
        <input
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="letters, digits, underscores"
          onKeyDown={(e) => e.key === "Enter" && name && submit()}
        />
      </label>
      <label className="field">
        Comment (optional)
        <input value={comment} onChange={(e) => setComment(e.target.value)} />
      </label>
      <div className="row end">
        <button onClick={onClose}>Cancel</button>
        <button className="primary" disabled={!name || busy} onClick={submit}>
          Create
        </button>
      </div>
    </Modal>
  );
}
