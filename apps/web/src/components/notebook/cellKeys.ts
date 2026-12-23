import type { KeyboardEvent } from "react";

export const KEYS: [string, string][] = [
  ["Ctrl+Enter", "run the cell"],
  ["Shift+Enter", "run the cell and go to the next one"],
  ["Esc", "leave the code and select the cell; then these keys work:"],
  ["↑ ↓", "select another cell"],
  ["Enter", "write in the cell"],
  ["A, B", "add a cell above or below"],
  ["D D", "delete the cell (asks first)"],
  ["Ctrl+Z", "bring a deleted cell back"],
];

export interface CellActions {
  run: () => void;
  next: () => void;
  edit: () => void;
  addAbove: () => void;
  addBelow: () => void;
  remove: () => void;
  undo: () => void;
}

/** Put the selection on a cell, not into its code. */
export const selectCell = (id: string) => document.querySelector<HTMLElement>(`[data-cell="${id}"]`)?.focus();

let lastD = 0;
/** Keys for a selected cell. While somebody writes in it, or in a field, they do nothing. */
export function cellKeys(e: KeyboardEvent<HTMLElement>, on: CellActions) {
  if (e.target !== e.currentTarget) return;
  const key = e.key.toLowerCase();
  const ctrl = e.ctrlKey || e.metaKey;
  const neighbour = (by: number) => {
    const all = [...document.querySelectorAll<HTMLElement>("[data-cell]")];
    all[all.indexOf(e.currentTarget) + by]?.focus();
  };
  let action: (() => void) | undefined;
  if (key === "enter") action = ctrl ? on.run : e.shiftKey ? on.next : on.edit;
  else if (ctrl) action = key === "z" ? on.undo : undefined;
  else if (key === "arrowup") action = () => neighbour(-1);
  else if (key === "arrowdown") action = () => neighbour(1);
  else if (key === "a") action = on.addAbove;
  else if (key === "b") action = on.addBelow;
  else if (key === "d" && !e.repeat) {
    const twice = e.timeStamp - lastD < 800;
    lastD = twice ? 0 : e.timeStamp;
    action = twice ? on.remove : () => {};
  }
  if (!action) return;
  e.preventDefault();
  action();
}
