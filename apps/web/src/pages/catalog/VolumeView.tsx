import { useState } from "react";
import { api } from "../../api";
import Icon from "../../components/Icon";
import Permissions from "../../components/Permissions";
import { Confirm, errMsg, ErrorBox, fmtBytes, Tabs, useAsync } from "../../components/ui";

export default function VolumeView({ name, onDeleted }: { name: string; onDeleted: () => void }) {
  const root = `/Volumes/${name.replace(/\./g, "/")}`;
  const [path, setPath] = useState(root);
  const [tab, setTab] = useState("Files");
  const files = useAsync(
    () =>
      api.get<{ files: { name: string; path: string; type: string; size: number | null }[] }>("/api/2.0/fs/list", {
        path,
      }),
    [path],
  );
  const [err, setErr] = useState<string | null>(null);
  const [del, setDel] = useState(false);
  const [busy, setBusy] = useState(false);
  const upload = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    setErr(null);
    try {
      await api.upload(`${path}/${f.name}`, f);
      files.reload();
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  };
  const [delFile, setDelFile] = useState<string | null>(null);
  const removeFile = async (path: string) => {
    setDelFile(null);
    try {
      await api.del("/api/2.0/fs", { path });
      files.reload();
    } catch (e) {
      setErr(errMsg(e));
    }
  };
  const remove = async () => {
    try {
      await api.del(`/api/2.1/unity-catalog/volumes/${name}`);
      onDeleted();
    } catch (e) {
      setErr(errMsg(e));
      setDel(false);
    }
  };
  const up = () => setPath((p) => (p.length > root.length ? p.slice(0, p.lastIndexOf("/")) : p));
  return (
    <div className="detail">
      <header className="detail-head">
        <h2>
          <Icon name="volume" size={20} /> {name}
        </h2>
        <button className="danger" onClick={() => setDel(true)}>
          Delete
        </button>
      </header>
      <Tabs tabs={["Files", "Permissions"]} active={tab} onChange={setTab} />
      {tab === "Files" && (
        <>
          <div className="row">
            <code className="path">{path}</code>
            <button onClick={up} disabled={path === root}>
              <Icon name="arrowUp" size={14} /> Up
            </button>
            <label className="button">
              {busy ? "Uploading…" : "Upload file"}
              <input
                type="file"
                hidden
                disabled={busy}
                onChange={(e) => {
                  upload(e.target.files?.[0]);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
          <ErrorBox error={files.error ?? err} />
          <table className="plain">
            <thead>
              <tr>
                <th>Name</th>
                <th>Size</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(files.data?.files ?? []).map((f) => (
                <tr key={f.path}>
                  <td>
                    {f.type === "DIRECTORY" ? (
                      <button className="link" onClick={() => setPath(f.path)}>
                        <Icon name="workspace" size={16} /> {f.name}
                      </button>
                    ) : (
                      <>
                        <Icon name="file" size={16} /> {f.name}
                      </>
                    )}
                  </td>
                  <td>{fmtBytes(f.size)}</td>
                  <td className="actions">
                    {f.type === "FILE" && (
                      <button
                        className="link"
                        onClick={() => api.download(f.path, f.name).catch((e) => setErr(errMsg(e)))}
                      >
                        Download
                      </button>
                    )}
                    <button className="link danger-text" onClick={() => setDelFile(f.path)}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
              {files.data && !files.data.files.length && (
                <tr>
                  <td colSpan={3} className="muted">
                    Empty. Upload a CSV, then in SQL:{" "}
                    <code>CREATE TABLE … AS SELECT * FROM read_csv('{path}/file.csv')</code>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </>
      )}
      {tab === "Permissions" && <Permissions type="volume" name={name} />}
      {delFile && (
        <Confirm
          danger
          title="Delete this file?"
          message={`${delFile} is removed for good.`}
          onNo={() => setDelFile(null)}
          onYes={() => removeFile(delFile)}
        />
      )}
      {del && (
        <Confirm
          danger
          title="Delete volume"
          message={`Delete volume "${name}" and all files in it?`}
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
    </div>
  );
}
