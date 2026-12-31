import { renderHook, waitFor, act } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { state } from "../test/fixtures";
import { useHouseholdSession } from "./useHouseholdSession";
import type { Account } from "../types";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
const account: Account = {
  user: { id: 1, name: "Test", username: "test" },
  active_household_id: "h-one",
  households: [
    { id: "h-one", name: "One", role: "owner", member_id: 1 },
    { id: "h-two", name: "Two", role: "owner", member_id: 2 },
  ],
};
beforeEach(() => {
  window.history.replaceState({}, "", "/");
  localStorage.clear();
});
it("validates membership and switches before loading a household deep link", async () => {
  window.history.replaceState({}, "", "/h/h-two/space/books");
  let active = "h-one";
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/auth/session")
      return { authenticated: true, registration_enabled: true };
    if (path === "/account") return { ...account, active_household_id: active };
    if (path === "/households/switch") {
      active = "h-two";
      return { ...account, active_household_id: active };
    }
    if (path === "/state")
      return { ...state, household: { ...state.household, id: active } };
    return { items: [] };
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state?.household.id).toBe("h-two"));
  const paths = vi.mocked(api).mock.calls.map((call) => call[0]);
  expect(paths.indexOf("/households/switch")).toBeLessThan(
    paths.indexOf("/state"),
  );
  expect(window.location.pathname).toBe("/h/h-two/space/books");
});
it("rejects a foreign household URL and retains only an authorized route", async () => {
  window.history.replaceState({}, "", "/h/foreign/record/private");
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/auth/session"
      ? { authenticated: true, registration_enabled: true }
      : path === "/account"
        ? account
        : path === "/state"
          ? state
          : { items: [] },
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state?.household.id).toBe("h-one"));
  expect(window.location.pathname).toBe("/h/h-one/home");
  expect(
    vi.mocked(api).mock.calls.some((call) => call[0] === "/households/switch"),
  ).toBe(false);
});
it("does not resurrect a private account when an account response arrives after logout", async () => {
  let finish: (value: unknown) => void = () => {};
  vi.mocked(api).mockImplementation((path) =>
    path === "/auth/session"
      ? Promise.resolve({ authenticated: true, registration_enabled: true })
      : path === "/account"
        ? new Promise((resolve) => {
            finish = resolve;
          })
        : Promise.resolve({ items: [] }),
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/account"));
  act(() => result.current.signOut());
  await act(async () => finish(account));
  expect(result.current.authenticated).toBe(false);
  expect(result.current.account).toBeNull();
  expect(result.current.state).toBeNull();
});
it("asks for the setup code only until the first account exists", async () => {
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/auth/session"
      ? { authenticated: false, registration_enabled: false, first_visit: true }
      : path === "/account"
        ? account
        : path === "/state"
          ? state
          : { items: [] },
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.firstVisit).toBe(true));
  act(() => result.current.signOut());
  expect(result.current.firstVisit).toBe(false);
});
it("reloads after a write even when an older account poll is still pending", async () => {
  window.history.replaceState({}, "", "/h/h-one/home");
  let reads = 0;
  let finish!: (value: unknown) => void;
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/auth/session")
      return { authenticated: true, registration_enabled: true };
    if (path === "/account") {
      reads++;
      if (reads === 2)
        return new Promise((resolve) => {
          finish = resolve;
        });
      return {
        ...account,
        preferences: {
          locale: "",
          theme_scheme: reads >= 3 ? "dark" : "inherit",
        },
      };
    }
    return path === "/state" ? state : { items: [] };
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state).not.toBeNull());
  let polling!: Promise<void>, afterWrite!: Promise<void>;
  act(() => {
    polling = result.current.reload();
  });
  await waitFor(() => expect(reads).toBe(2));
  act(() => {
    afterWrite = result.current.reload();
  });
  await act(async () => {
    finish(account);
    await Promise.all([polling, afterWrite]);
  });
  expect(reads).toBe(3);
  expect(result.current.account?.preferences?.theme_scheme).toBe("dark");
});
it("flushes a queued offline sign-out before considering session restoration", async () => {
  const { queueLogout, clearQueuedLogout } = await import("../offline");
  queueLogout();
  vi.mocked(api).mockResolvedValue({ ok: true });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/auth/logout", {}));
  expect(result.current.authenticated).toBe(false);
  expect(
    vi.mocked(api).mock.calls.some((call) => call[0] === "/auth/session"),
  ).toBe(false);
  clearQueuedLogout();
});

it("pauses account polling while a household creation response is pending", async () => {
  window.history.replaceState({}, "", "/h/h-one/home");
  let active = "h-one";
  let finish!: (value: Account) => void;
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/auth/session")
      return { authenticated: true, registration_enabled: true };
    if (path === "/account") return { ...account, active_household_id: active };
    if (path === "/state")
      return { ...state, household: { ...state.household, id: active } };
    return { items: [] };
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state?.household.id).toBe("h-one"));
  const reads = () =>
    vi.mocked(api).mock.calls.filter(([path]) => path === "/account").length;
  const before = reads();
  let changing!: Promise<void>;
  act(() => {
    changing = result.current.changeHousehold(
      () =>
        new Promise<Account>((resolve) => {
          finish = resolve;
        }),
    );
  });
  await act(async () => {
    window.dispatchEvent(new Event("focus"));
    await result.current.reload();
    await result.current.refresh();
  });
  expect(reads()).toBe(before);
  expect(result.current.state).toBeNull();
  await act(async () => {
    active = "h-two";
    finish({ ...account, active_household_id: active });
    await changing;
  });
  expect(result.current.state?.household.id).toBe("h-two");
  expect(window.location.pathname).toBe("/h/h-two/home");
  expect(
    vi.mocked(api).mock.calls.some(([path]) => path === "/households/switch"),
  ).toBe(false);
});

it("drains an old account poll before changing the session household", async () => {
  window.history.replaceState({}, "", "/h/h-one/home");
  let reads = 0;
  let finish!: (value: Account) => void;
  let active = "h-one";
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/auth/session")
      return { authenticated: true, registration_enabled: true };
    if (path === "/account") {
      if (++reads === 2)
        return new Promise<Account>((resolve) => {
          finish = resolve;
        });
      return { ...account, active_household_id: active };
    }
    if (path === "/state")
      return { ...state, household: { ...state.household, id: active } };
    return { items: [] };
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state?.household.id).toBe("h-one"));
  let polling!: Promise<void>, changing!: Promise<void>;
  act(() => {
    polling = result.current.reload();
  });
  await waitFor(() => expect(reads).toBe(2));
  const action = vi.fn(async () => {
    active = "h-two";
    return { ...account, active_household_id: active };
  });
  act(() => {
    changing = result.current.changeHousehold(action);
  });
  expect(action).not.toHaveBeenCalled();
  await act(async () => {
    finish(account);
    await Promise.all([polling, changing]);
  });
  expect(action).toHaveBeenCalledOnce();
  expect(result.current.state?.household.id).toBe("h-two");
  expect(window.location.pathname).toBe("/h/h-two/home");
});
it("keeps an offline sign-out private on reconnect and flushes the server session first", async () => {
  const { logoutPending, clearQueuedLogout } = await import("../offline");
  let online = true;
  vi.spyOn(navigator, "onLine", "get").mockImplementation(() => online);
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/auth/session"
      ? { authenticated: true, registration_enabled: true }
      : path === "/account"
        ? account
        : path === "/state"
          ? state
          : { items: [] },
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.state).not.toBeNull());
  act(() => {
    online = false;
    result.current.signOut();
  });
  expect(logoutPending()).toBe(true);
  vi.mocked(api).mockClear();
  act(() => {
    online = true;
    window.dispatchEvent(new Event("online"));
  });
  await waitFor(() => expect(api).toHaveBeenCalledWith("/auth/logout", {}));
  expect(result.current.authenticated).toBe(false);
  expect(result.current.state).toBeNull();
  expect(
    vi.mocked(api).mock.calls.some((call) => call[0] === "/auth/session"),
  ).toBe(false);
  clearQueuedLogout();
});
