import type { Account, Notice, QueryResult, Receipt, State } from "./types";
const KEY = "household.offline.v1";
const OPT = "household.offline.optin.v1";
const TTL = 24 * 60 * 60 * 1000;
const MAX = 2 * 1024 * 1024;
export type OfflineSnapshot = {
  identity: string;
  savedAt: number;
  account: Account;
  state: State;
  history: Receipt[];
  notices: Notice[];
  queries: Record<string, QueryResult>;
};
let active: OfflineSnapshot | null = null;
const get = (key: string) => {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
};
const set = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
};
export const identity = (account: Account, state: State) =>
  `${account.user.id}:${state.household.id}:${state.member.id}:${state.member.role}`;
export function offlineEnabled(account: Account, state: State) {
  return get(OPT) === identity(account, state);
}
export function clearOffline() {
  active = null;
  try {
    localStorage.removeItem(KEY);
    localStorage.removeItem(OPT);
  } catch {
    /* Storage restrictions must never prevent sign-out. */
  }
}
export function enableOffline(account: Account, state: State) {
  clearOffline();
  return set(OPT, identity(account, state));
}
export function saveOffline(
  account: Account,
  state: State,
  history: Receipt[],
  notices: Notice[],
) {
  const key = identity(account, state);
  if (active && active.identity !== key) {
    clearOffline();
    return;
  }
  if (!offlineEnabled(account, state)) return;
  const sameVersion =
    active?.state.household.version === state.household.version;
  active = {
    identity: key,
    savedAt: Date.now(),
    account,
    state,
    history,
    notices,
    queries: sameVersion ? (active?.queries ?? {}) : {},
  };
  persist();
}
function persist() {
  if (!active) return;
  // An address that opens a private file without signing in does not belong on the disk.
  const strip = (key: string, value: unknown) =>
    key === "ticket" ? undefined : value;
  let raw = JSON.stringify(active, strip);
  if (raw.length > MAX) {
    active.queries = {};
    raw = JSON.stringify(active, strip);
  }
  if (raw.length <= MAX) set(KEY, raw);
}
export function rememberQuery(
  query: unknown,
  result: QueryResult,
  source: State,
) {
  if (
    !active ||
    navigator.onLine === false ||
    active.state.household.id !== source.household.id ||
    active.state.household.version !== source.household.version ||
    active.state.member.id !== source.member.id ||
    active.state.member.role !== source.member.role
  )
    return;
  active.queries[JSON.stringify(query)] = result;
  persist();
}
export function offlineQuery(query: unknown): QueryResult | null {
  return active?.queries[JSON.stringify(query)] ?? null;
}
export function readOffline(): OfflineSnapshot | null {
  try {
    const value = JSON.parse(get(KEY) || "null") as OfflineSnapshot | null;
    if (
      !value ||
      value.identity !== get(OPT) ||
      Date.now() - value.savedAt > TTL
    ) {
      clearOffline();
      return null;
    }
    active = value;
    return value;
  } catch {
    clearOffline();
    return null;
  }
}
export function offlineRecord(key: string) {
  return Object.values(active?.queries ?? {})
    .flatMap((query) => query.rows)
    .find((record) => record.key === key);
}

const LOGOUT = "household.logout.pending.v1";
let logoutQueued = false;
export function queueLogout() {
  logoutQueued = true;
  set(LOGOUT, "1");
}
export function logoutPending() {
  return logoutQueued || get(LOGOUT) === "1";
}
export function clearQueuedLogout() {
  logoutQueued = false;
  try {
    localStorage.removeItem(LOGOUT);
  } catch {
    /* Keep local sign-out usable when storage is restricted. */
  }
}
