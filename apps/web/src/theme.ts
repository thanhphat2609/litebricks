import { useEffect, useState } from "react";

export type ThemePref = "system" | "light" | "dark";
const KEY = "lb_theme";
const EVENT = "lb-theme";

const read = (): ThemePref => {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
};
const systemDark = () => typeof window !== "undefined" && !!window.matchMedia?.("(prefers-color-scheme: dark)").matches;
export const resolve = (pref: ThemePref): "light" | "dark" =>
  pref === "system" ? (systemDark() ? "dark" : "light") : pref;

export function applyTheme(pref: ThemePref = read()) {
  document.documentElement.dataset.theme = resolve(pref);
  document.documentElement.style.colorScheme = resolve(pref);
}

export function setThemePref(pref: ThemePref) {
  try {
    pref === "system" ? localStorage.removeItem(KEY) : localStorage.setItem(KEY, pref);
  } catch {
    /* private mode */
  }
  applyTheme(pref);
  window.dispatchEvent(new Event(EVENT));
}

/** Current preference and the resolved light/dark value; re-renders on change (including OS changes). */
export function useTheme() {
  const [pref, setPref] = useState<ThemePref>(read);
  const [resolved, setResolved] = useState<"light" | "dark">(resolve(read()));
  useEffect(() => {
    const sync = () => {
      const p = read();
      setPref(p);
      setResolved(resolve(p));
      applyTheme(p);
    };
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    window.addEventListener(EVENT, sync);
    mq?.addEventListener("change", sync);
    return () => {
      window.removeEventListener(EVENT, sync);
      mq?.removeEventListener("change", sync);
    };
  }, []);
  return { pref, resolved, setPref: setThemePref };
}
