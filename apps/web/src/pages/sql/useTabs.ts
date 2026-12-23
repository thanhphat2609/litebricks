import { useCallback, useEffect, useState } from "react";

export interface QueryTab {
  id: string;
  name: string;
  sql: string;
}
interface State {
  tabs: QueryTab[];
  active: string;
}

export const SAMPLE = `-- Ctrl+Enter runs the selection (or the whole editor)
SELECT 'hello lakehouse' AS greeting, 42 AS answer;`;
export const isBlank = (t: QueryTab) => !t.sql.trim() || t.sql === SAMPLE;

function nextTab(tabs: QueryTab[], sql: string): QueryTab {
  let no = 1;
  while (tabs.some((t) => t.name === `Query ${no}`)) no++;
  return { id: Math.random().toString(36).slice(2, 10), name: `Query ${no}`, sql };
}

/** Show this text: in its own tab when it is already open, in a tab without work, or in a new one. */
function show({ tabs, active }: State, sql: string): State {
  const same = tabs.find((t) => t.sql === sql);
  if (same) return { tabs, active: same.id };
  const current = tabs.find((t) => t.id === active);
  if (current && isBlank(current)) return { tabs: tabs.map((t) => (t === current ? { ...t, sql } : t)), active };
  const tab = nextTab(tabs, sql);
  return { tabs: [...tabs, tab], active: tab.id };
}

function load(key: string, sql: string | null): State {
  let state: State = { tabs: [], active: "" };
  try {
    const kept = JSON.parse(localStorage.getItem(key) ?? "null") as State | null;
    if (kept?.tabs?.length) state = kept;
  } catch {
    /* start with an empty editor */
  }
  if (!state.tabs.some((t) => t.id === state.active)) state.active = state.tabs[0]?.id ?? "";
  if (sql !== null) return show(state, sql);
  return state.tabs.length ? state : show(state, SAMPLE);
}

/** The queries of the SQL editor, kept in this browser for each user. */
export default function useTabs(user: string, sql: string | null) {
  const key = `lb_tabs:${user}`;
  const [state, setState] = useState(() => load(key, sql));
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify(state));
    } catch {
      /* private window: the tabs last until the page is closed */
    }
  }, [key, state]);
  const change = useCallback(
    (id: string, patch: Partial<QueryTab>) =>
      setState((s) => ({ ...s, tabs: s.tabs.map((t) => (t.id === id ? { ...t, ...patch } : t)) })),
    [],
  );
  const select = (id: string) => setState((s) => ({ ...s, active: id }));
  const open = () =>
    setState((s) => {
      const tab = nextTab(s.tabs, "");
      return { tabs: [...s.tabs, tab], active: tab.id };
    });
  const close = (id: string) =>
    setState((s) => {
      const at = s.tabs.findIndex((t) => t.id === id);
      const tabs = s.tabs.filter((t) => t.id !== id);
      if (!tabs.length) tabs.push(nextTab([], ""));
      const active = s.active === id ? tabs[Math.min(at, tabs.length - 1)].id : s.active;
      return { tabs, active };
    });
  return { tabs: state.tabs, active: state.tabs.find((t) => t.id === state.active)!, change, select, open, close };
}
