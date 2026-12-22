import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errMsg } from "../ui";

export type Kind = "sql" | "check" | "python" | "markdown";
export interface NbCell {
  id: string;
  kind: Kind;
  source: string;
  name: string | null;
  connection: string | null;
}
export type Output =
  | { type: "text" | "message" | "error"; text: string }
  | { type: "table"; columns: { name: string; type?: string }[]; rows: unknown[][]; truncated: boolean };
export interface CellRun {
  status: string;
  outputs: Output[];
  started_at: string | null;
  ended_at: string | null;
}
interface Session {
  id: string;
  status: "QUEUED" | "RUNNING" | "CLOSED";
  message: string | null;
  rev: number;
}
interface State {
  session: Session | null;
  cells: (CellRun & { id: string; cell: Omit<NbCell, "id"> })[];
}

const URL = "/api/2.0/notebooks";
const newId = () => Math.random().toString(36).slice(2, 10);
export const isActive = (r?: CellRun) => r?.status === "QUEUED" || r?.status === "RUNNING";
const content = (c: Omit<NbCell, "id">) => JSON.stringify([c.kind, c.source, c.name, c.connection]);
const strip = (cells: NbCell[]) => cells.map(({ id: _, ...c }) => c);

/** The cells of a notebook file, and the results of the user's session of that notebook. */
export function useNotebook(path: string) {
  const [cells, setCells] = useState<NbCell[] | null>(null);
  const [saved, setSaved] = useState("");
  const [runs, setRuns] = useState<Record<string, CellRun>>({});
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState<string | null>(null);
  const cellsRef = useRef<NbCell[]>([]);
  const sessionRef = useRef<Session | null>(null);
  const alive = useRef(true);
  cellsRef.current = cells ?? [];

  const accept = useCallback((s: State) => {
    if (!alive.current) return;
    const old = sessionRef.current;
    if (old && s.session?.id === old.id && s.session.rev < old.rev) return; // an answer that was overtaken
    const same = !!old && s.session?.id === old.id;
    sessionRef.current = s.session;
    setSession(s.session);
    setRuns((r) => ({ ...(same ? r : {}), ...Object.fromEntries(s.cells.map((c) => [c.id, c])) }));
  }, []);

  const guard = useCallback(async (fn: () => Promise<void>) => {
    try {
      setError(null);
      await fn();
    } catch (e) {
      if (alive.current) setError(errMsg(e));
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    guard(async () => {
      const [file, state] = await Promise.all([
        api.get<{ cells: Omit<NbCell, "id">[] }>(URL, { path }),
        api.get<State>(`${URL}/state`, { path }),
      ]);
      if (!alive.current) return;
      // give a cell the id of its last run, so results are still there after a reload
      const known = [...state.cells];
      const list = file.cells.map(({ kind, source, name, connection }) => {
        const c = { kind, source, name, connection };
        const i = known.findIndex((k) => content(k.cell) === content(c));
        return { id: i >= 0 ? known.splice(i, 1)[0].id : newId(), ...c };
      });
      const first: NbCell[] = list.length
        ? list
        : [{ id: newId(), kind: "sql", source: "", name: null, connection: null }];
      setCells(first);
      setSaved(JSON.stringify(strip(first)));
      accept(state);
    });
    return () => {
      alive.current = false;
    };
  }, [path, accept, guard]);

  const active = Object.values(runs).some(isActive);
  const open = session !== null && session.status !== "CLOSED";
  useEffect(() => {
    if (!open) return;
    const t = setInterval(
      () => {
        const s = sessionRef.current;
        api
          .get<State>(`${URL}/state`, { path, session: s?.id, since: s?.rev })
          .then(accept)
          .catch(() => {
            /* next try */
          });
      },
      active ? 400 : 5000,
    );
    return () => clearInterval(t);
  }, [open, active, path, accept]);

  const dirty = cells !== null && JSON.stringify(strip(cells)) !== saved;
  const store = async () => {
    const body = strip(cellsRef.current);
    await api.put(URL, { path, cells: body });
    setSaved(JSON.stringify(body));
  };
  const save = () => guard(store);
  const run = (ids?: string[]) =>
    guard(async () => {
      const list = cellsRef.current.filter(
        (c) => (!ids || ids.includes(c.id)) && c.kind !== "markdown" && c.source.trim(),
      );
      if (!list.length) return;
      await store();
      accept(await api.post<State>(`${URL}/run`, { path, cells: list }));
    });
  const stop = () => guard(async () => accept(await api.post<State>(`${URL}/interrupt`, { path })));
  const restart = () => guard(async () => accept(await api.post<State>(`${URL}/restart`, { path })));

  const change = (id: string, patch: Partial<NbCell>) =>
    setCells((l) => l!.map((c) => (c.id === id ? { ...c, ...patch } : c)));
  const add = (at: number, kind: Kind) =>
    setCells((l) => [
      ...l!.slice(0, at),
      { id: newId(), kind, source: "", name: null, connection: null },
      ...l!.slice(at),
    ]);
  const remove = (id: string) => setCells((l) => l!.filter((c) => c.id !== id));
  const move = (id: string, by: number) =>
    setCells((l) => {
      const i = l!.findIndex((c) => c.id === id),
        next = [...l!];
      if (i + by < 0 || i + by >= next.length) return l;
      next.splice(i + by, 0, ...next.splice(i, 1));
      return next;
    });
  return { cells, runs, session, active, dirty, error, save, run, stop, restart, change, add, remove, move };
}
