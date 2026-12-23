import { useEffect, useRef, useState } from "react";
import { api, QueryResult } from "../../api";
import { errMsg } from "../../components/ui";

export interface Run {
  id: string;
  running: boolean;
  stopping?: boolean;
  text: string; // the whole editor when the query started
  result: QueryResult | null;
  error: string | null;
}
export interface Statement {
  statement: string;
  catalog: string | null;
  schema: string | null;
  row_limit: number;
}

/** What each tab runs, and its last result. Tabs can run at the same time. */
export default function useRuns() {
  const [runs, setRuns] = useState<Record<string, Run>>({});
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // only for the run that the tab shows; an older one may still answer
  const patch = (tab: string, id: string, p: Partial<Run>) =>
    alive.current && setRuns((all) => (all[tab]?.id === id ? { ...all, [tab]: { ...all[tab], ...p } } : all));

  const start = async (tab: string, text: string, body: Statement): Promise<QueryResult | null> => {
    if (runs[tab]?.running) return null;
    const id = crypto.getRandomValues(new Uint32Array(4)).join("-");
    setRuns((all) => ({
      ...all,
      [tab]: { id, running: true, text, result: all[tab]?.result ?? null, error: null },
    }));
    try {
      const result = await api.post<QueryResult>("/api/2.0/sql/statements", { ...body, id });
      patch(tab, id, { running: false, result });
      return result;
    } catch (e) {
      patch(tab, id, { running: false, result: null, error: errMsg(e) });
      return null;
    }
  };
  const stop = async (tab: string) => {
    const run = runs[tab];
    if (!run?.running) return;
    patch(tab, run.id, { stopping: true });
    try {
      await api.post(`/api/2.0/sql/statements/${run.id}/cancel`, {});
    } catch {
      /* it still runs: the button can be pressed again */
    }
    patch(tab, run.id, { stopping: false });
  };
  return { runs, start, stop };
}
