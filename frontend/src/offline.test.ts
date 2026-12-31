import { beforeEach, expect, it, vi } from "vitest";
import {
  clearOffline,
  enableOffline,
  saveOffline,
  rememberQuery,
  offlineQuery,
  readOffline,
} from "./offline";
import { state } from "./test/fixtures";
import type { Account, QueryResult } from "./types";
const account: Account = {
  user: { id: 1, username: "test", name: "Test" },
  households: [
    {
      id: state.household.id,
      name: state.household.name,
      role: "owner",
      member_id: 1,
    },
  ],
  active_household_id: state.household.id,
};
const query = { type_key: "books", limit: 100 };
const rows: QueryResult = {
  rows: [
    {
      key: "private",
      kind: "record",
      owner_id: 1,
      body: {
        type_key: "books",
        data: { title: "Private record" },
        visibility: "private",
      },
    },
  ],
  total: 1,
  truncated: false,
  value: null,
};
beforeEach(() => clearOffline());
it("requires explicit opt-in and clears all records on logout or household switch", () => {
  saveOffline(account, state, [], []);
  expect(readOffline()).toBeNull();
  enableOffline(account, state);
  saveOffline(account, state, [], []);
  rememberQuery(query, rows, state);
  expect(offlineQuery(query)).toEqual(rows);
  clearOffline();
  expect(readOffline()).toBeNull();
  expect(offlineQuery(query)).toBeNull();
});
it("invalidates old rows on version changes and refuses late old-version responses", () => {
  enableOffline(account, state);
  saveOffline(account, state, [], []);
  rememberQuery(query, rows, state);
  const next = { ...state, household: { ...state.household, version: 2 } };
  saveOffline(account, next, [], []);
  expect(offlineQuery(query)).toBeNull();
  rememberQuery(query, rows, state);
  expect(offlineQuery(query)).toBeNull();
  rememberQuery(query, { ...rows, rows: [] }, next);
  expect(offlineQuery(query)?.rows).toEqual([]);
});
it("erases copies after role changes and expires snapshots after 24 hours", () => {
  enableOffline(account, state);
  saveOffline(account, state, [], []);
  saveOffline(
    account,
    { ...state, member: { ...state.member, role: "viewer" } },
    [],
    [],
  );
  expect(readOffline()).toBeNull();
  enableOffline(account, state);
  saveOffline(account, state, [], []);
  vi.spyOn(Date, "now").mockReturnValue(Date.now() + 86400001);
  expect(readOffline()).toBeNull();
});
it("storage restrictions never break logout, login, or enabling offline access", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new DOMException("denied");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("full");
  });
  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
    throw new DOMException("denied");
  });
  expect(() => clearOffline()).not.toThrow();
  expect(enableOffline(account, state)).toBe(false);
  expect(readOffline()).toBeNull();
});
