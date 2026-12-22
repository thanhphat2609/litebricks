import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, TableDetail } from "../../api";
import { Selection } from "../../components/CatalogTree";
import Icon from "../../components/Icon";
import Permissions from "../../components/Permissions";
import {
  Badge,
  Confirm,
  errMsg,
  ErrorBox,
  fmtBytes,
  fmtTime,
  KeyValues,
  Spinner,
  Tabs,
  useAsync,
} from "../../components/ui";
import Files from "./Files";
import Lineage from "./Lineage";
import { Columns, History, Sample } from "./TableTabs";

export default function TableView({
  name,
  onSelect,
  onDeleted,
}: {
  name: string;
  onSelect: (s: Selection) => void;
  onDeleted: () => void;
}) {
  const nav = useNavigate();
  const [tab, setTab] = useState("Columns");
  const t = useAsync(() => api.get<TableDetail>(`/api/2.1/unity-catalog/tables/${name}`), [name]);
  const [del, setDel] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const remove = async () => {
    try {
      await api.del(`/api/2.1/unity-catalog/tables/${name}`);
      onDeleted();
    } catch (e) {
      setErr(errMsg(e));
      setDel(false);
    }
  };
  const d = t.data;
  const tabs = [
    "Columns",
    "Sample data",
    ...(d?.table_type === "VIEW" ? ["Definition"] : ["History"]),
    "Lineage",
    "Permissions",
    "Details",
  ];
  return (
    <div className="detail">
      <header className="detail-head">
        <h2>
          <Icon name={d?.table_type === "VIEW" ? "view" : "table"} size={20} /> {name}{" "}
          {d && <Badge status={d.table_type} />}
        </h2>
        <div className="row">
          <button
            className="primary"
            onClick={() => nav(`/sql?q=${encodeURIComponent(`SELECT * FROM ${name} LIMIT 100`)}`)}
          >
            Open in SQL editor
          </button>
          <button className="danger" onClick={() => setDel(true)}>
            Drop
          </button>
        </div>
      </header>
      <ErrorBox error={t.error ?? err} />
      {t.loading && !d && <Spinner />}
      {d && (
        <>
          {d.comment && <p className="hint">{d.comment}</p>}
          <Tabs tabs={tabs} active={tabs.includes(tab) ? tab : "Columns"} onChange={setTab} />
          {tab === "Columns" && <Columns cols={d.columns} />}
          {tab === "Sample data" && <Sample name={name} />}
          {tab === "History" && <History name={name} />}
          {tab === "Definition" && <pre className="code">{d.view_definition}</pre>}
          {tab === "Lineage" && <Lineage name={name} onSelect={onSelect} />}
          {tab === "Permissions" && <Permissions type="table" name={name} />}
          {tab === "Details" && (
            <KeyValues
              items={[
                ["Owner", d.owner],
                ["Type", d.table_type],
                ["Location", d.storage_location && <code>{d.storage_location}</code>],
                ["Delta version", d.version],
                [
                  "Files",
                  <Files key="files" name={name} total={d.num_files} small={d.small_files ?? 0} onDone={t.reload} />,
                ],
                ["Size", fmtBytes(d.size_bytes)],
                ["Created", fmtTime(d.created_at)],
                ["Updated", fmtTime(d.updated_at)],
              ]}
            />
          )}
        </>
      )}
      {del && (
        <Confirm
          danger
          title="Drop table"
          message={
            d?.table_type === "EXTERNAL"
              ? `Unregister "${name}"? The external data files are kept.`
              : `Drop "${name}"${d?.table_type === "MANAGED" ? " and delete its data" : ""}? This cannot be undone.`
          }
          onYes={remove}
          onNo={() => setDel(false)}
        />
      )}
    </div>
  );
}
