import { useEffect, useState } from "react";
import { api } from "./api";

export interface Attention {
  failed_runs: { run_id: string; job_name: string; ended_at: string }[];
  cleanup: boolean; // a list of old things waits for an admin's yes
}

let last: Attention | null = null;
const listeners = new Set<(a: Attention) => void>();
let timer: ReturnType<typeof setInterval> | undefined;

/** Ask the server again now. Everything that shows it changes together. */
export async function refreshAttention() {
  try {
    last = await api.get<Attention>("/api/2.0/attention");
    listeners.forEach((l) => l(last!));
  } catch {
    /* the next try */
  }
}
export async function markSeen(run: string) {
  await api.post(`/api/2.0/attention/${run}/seen`).catch(() => {});
  await refreshAttention();
}

/** What needs this person: failed runs, and for admins the clean-up. */
export function useAttention(): Attention | null {
  const [now, setNow] = useState(last);
  useEffect(() => {
    listeners.add(setNow);
    if (listeners.size === 1) {
      refreshAttention();
      timer = setInterval(() => document.hidden || refreshAttention(), 20000);
    }
    return () => {
      listeners.delete(setNow);
      if (listeners.size) return;
      clearInterval(timer);
      last = null; // somebody else may sign in
    };
  }, []);
  return now;
}
