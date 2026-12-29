/*
 * Structured client error log.
 *
 * Kept in memory, bounded, and deliberately free of payload contents: an entry records what failed, where, and
 * the shape of the problem — never a balance, a token or a response body. The support screen and the error
 * boundary read from here so a user can paste something useful without leaking account data.
 */

export type ErrorKind =
  | "network"
  | "http"
  | "malformed-json"
  | "schema"
  | "render"
  | "offline"
  | "service-worker";

export interface ErrorEntry {
  id: number;
  at: string;
  kind: ErrorKind;
  source: string;
  message: string;
  status?: number;
  problems?: string[];
}

const MAX_ENTRIES = 40;
let nextId = 1;
const entries: ErrorEntry[] = [];
const listeners = new Set<(entries: ErrorEntry[]) => void>();

function notify() {
  const snapshot = [...entries];
  listeners.forEach((listener) => listener(snapshot));
}

export function logError(entry: Omit<ErrorEntry, "id" | "at">): ErrorEntry {
  const record: ErrorEntry = { id: nextId++, at: new Date().toISOString(), ...entry };
  entries.unshift(record);
  if (entries.length > MAX_ENTRIES) entries.length = MAX_ENTRIES;
  // Also surface it in the console for anyone with devtools open; the in-app log is the durable copy.
  console.warn(`[${record.kind}] ${record.source}: ${record.message}`);
  notify();
  return record;
}

export function getErrorLog(): ErrorEntry[] {
  return [...entries];
}

export function subscribeErrorLog(listener: (entries: ErrorEntry[]) => void): () => void {
  listeners.add(listener);
  listener(getErrorLog());
  return () => listeners.delete(listener);
}

export function clearErrorLog(): void {
  entries.length = 0;
  notify();
}

/** Compact, copy-pasteable support text. Contains no response bodies. */
export function formatErrorLog(list: ErrorEntry[] = getErrorLog()): string {
  if (!list.length) return "No client errors recorded.";
  return list
    .map((entry) => {
      const parts = [`${entry.at} ${entry.kind} ${entry.source}: ${entry.message}`];
      if (entry.status) parts.push(`status=${entry.status}`);
      if (entry.problems?.length) parts.push(entry.problems.join(" | "));
      return parts.join(" · ");
    })
    .join("\n");
}
