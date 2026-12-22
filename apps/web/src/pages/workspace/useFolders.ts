import { useCallback, useEffect, useState } from "react";
import { api, WsObject } from "../../api";
import { errMsg } from "../../components/ui";

/** The folders that were read so far, and which are open in the tree. The user's own folder starts open. */
export default function useFolders(home: string, onError: (message: string | null) => void) {
  const [dirs, setDirs] = useState<Record<string, WsObject[]>>({});
  const [open, setOpen] = useState<Record<string, boolean>>({ "": true });

  const load = useCallback(
    async (path: string) => {
      try {
        const r = await api.get<{ objects: WsObject[] }>("/api/2.0/workspace/list", { path });
        setDirs((d) => ({ ...d, [path]: r.objects }));
        onError(null);
      } catch (e) {
        onError(errMsg(e));
      }
    },
    [onError],
  );

  useEffect(() => {
    load("");
    // open the user's home folder by default
    const parts = home.split("/");
    const chain = parts.map((_, i) => parts.slice(0, i + 1).join("/"));
    setOpen((o) => ({ ...o, ...Object.fromEntries(chain.map((c) => [c, true])) }));
    chain.forEach((c) => load(c));
  }, [load, home]);

  const toggle = (p: string) => {
    const next = !open[p];
    setOpen((o) => ({ ...o, [p]: next }));
    if (next) load(p);
  };
  const expand = (p: string) => setOpen((o) => ({ ...o, [p]: true }));

  return { dirs, open, load, toggle, expand };
}
