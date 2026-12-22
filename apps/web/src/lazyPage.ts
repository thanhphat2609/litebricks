import { ComponentType, lazy } from "react";

const KEY = "lb_reloaded";

/** A page in its own file, loaded when it is first opened.
 *  After an upgrade the old file is gone from the server: load the new version of the app, once. */
export function lazyPage<P>(load: () => Promise<{ default: ComponentType<P> }>) {
  return lazy(() =>
    load()
      .then((m) => {
        sessionStorage.removeItem(KEY);
        return m;
      })
      .catch((e) => {
        if (sessionStorage.getItem(KEY)) throw e;
        sessionStorage.setItem(KEY, "1");
        window.location.reload();
        return new Promise<never>(() => {});
      }),
  );
}
