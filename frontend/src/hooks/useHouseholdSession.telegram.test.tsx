import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import {
  exchangeTelegramSession,
  renewTelegramSession,
  telegramBearer,
} from "../telegramAuth";
import { mockTelegram } from "../test/telegram";
import { useHouseholdSession } from "./useHouseholdSession";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
vi.mock("../telegramAuth", () => ({
  exchangeTelegramSession: vi.fn(),
  renewTelegramSession: vi.fn(),
  telegramBearer: vi.fn(),
  clearTelegramSession: vi.fn(),
}));
beforeEach(() => {
  window.history.replaceState({}, "", "/tg/");
  mockTelegram();
  vi.mocked(telegramBearer).mockReturnValue("");
  vi.mocked(api).mockResolvedValue({
    authenticated: false,
    registration_enabled: true,
  });
});
afterEach(() => {
  delete window.Telegram;
  window.history.replaceState({}, "", "/");
});
it("boots an unlinked signed launch with its invite and retains only the ticket", async () => {
  vi.mocked(exchangeTelegramSession).mockResolvedValue({
    linked: false,
    ticket: "signed-ticket",
    start_param: "inv_fixture-token",
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.authenticated).toBe(false));
  expect(result.current.telegramLink?.ticket).toBe("signed-ticket");
  expect(result.current.invite).toBe("fixture-token");
  expect(api).not.toHaveBeenCalledWith("/account");
});
it("allows the direct bot URL invite hint only when the signed launch has no start parameter", async () => {
  window.history.replaceState({}, "", "/tg/?startapp=inv_url-hint");
  vi.mocked(exchangeTelegramSession).mockResolvedValue({
    linked: false,
    ticket: "signed-ticket",
  });
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.invite).toBe("url-hint"));
  expect(window.location.search).toBe("");
});
it("shows fresh-launch help when a cached bearer belongs to a revoked launch", async () => {
  vi.mocked(exchangeTelegramSession).mockResolvedValue({
    linked: true,
    token: "hh_tg_cached",
  });
  vi.mocked(telegramBearer).mockReturnValue("hh_tg_cached");
  vi.mocked(renewTelegramSession).mockRejectedValue(
    new Error("Close and reopen Telegram"),
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(result.current.authenticated).toBe(false));
  expect(result.current.error).toBe("Close and reopen Telegram");
  expect(result.current.account).toBeNull();
});
it("ignores a boot response which finishes after the user signed out", async () => {
  vi.mocked(exchangeTelegramSession).mockResolvedValue({
    linked: true,
    token: "hh_tg_fixture",
  });
  let resolve!: (value: unknown) => void;
  vi.mocked(api).mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  const { result } = renderHook(() => useHouseholdSession(vi.fn()));
  await waitFor(() => expect(api).toHaveBeenCalledWith("/auth/session"));
  act(() => result.current.signOut());
  await act(async () =>
    resolve({ authenticated: true, registration_enabled: true }),
  );
  expect(result.current.authenticated).toBe(false);
  expect(result.current.state).toBeNull();
  expect(api).not.toHaveBeenCalledWith("/account");
});
