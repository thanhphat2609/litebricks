import { useState } from "react";
import Icon from "../../components/Icon";
import { Modal, Spinner } from "../../components/ui";
import { isBlank, QueryTab } from "./useTabs";

interface Props {
  tabs: QueryTab[];
  active: string;
  running: (id: string) => boolean;
  onSelect: (id: string) => void;
  onOpen: () => void;
  onClose: (id: string) => void;
  onRename: (id: string, name: string) => void;
}

/** The open queries. Double-click a name to change it. */
export default function TabBar({ tabs, active, running, onSelect, onOpen, onClose, onRename }: Props) {
  const [naming, setNaming] = useState<string | null>(null);
  const [closing, setClosing] = useState<QueryTab | null>(null);
  const rename = (t: QueryTab, name: string) => {
    if (name.trim()) onRename(t.id, name.trim());
    setNaming(null);
  };
  return (
    <div className="query-tabs">
      <div className="query-tab-list" role="tablist" aria-label="Queries">
        {tabs.map((t) => (
          <div key={t.id} className={`query-tab ${t.id === active ? "active" : ""}`}>
            {naming === t.id ? (
              <input
                autoFocus
                aria-label="Query name"
                defaultValue={t.name}
                onFocus={(e) => e.target.select()}
                onBlur={(e) => rename(t, e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") rename(t, e.currentTarget.value);
                  if (e.key === "Escape") setNaming(null);
                }}
              />
            ) : (
              <button
                role="tab"
                aria-selected={t.id === active}
                title="Double-click to rename"
                onClick={() => onSelect(t.id)}
                onDoubleClick={() => setNaming(t.id)}
              >
                {running(t.id) && <Spinner />}
                {t.name}
              </button>
            )}
            <button
              className="icon-btn"
              aria-label={`Close ${t.name}`}
              title="Close"
              onClick={() => (isBlank(t) ? onClose(t.id) : setClosing(t))}
            >
              <Icon name="x" size={12} />
            </button>
          </div>
        ))}
      </div>
      <button className="icon-btn" aria-label="New query" title="New query" onClick={onOpen}>
        <Icon name="plus" size={15} />
      </button>
      {closing && (
        <Modal title={`Close ${closing.name}?`} onClose={() => setClosing(null)}>
          <p>Its text is not kept. Queries that you ran stay in the query history.</p>
          <div className="row end">
            <button onClick={() => setClosing(null)}>Cancel</button>
            <button
              className="danger"
              onClick={() => {
                onClose(closing.id);
                setClosing(null);
              }}
            >
              Close query
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
