import { afterEach, expect, it, vi } from "vitest";
import {
  clearTelegramSession,
  exchangeTelegramSession,
  saveTelegramSession,
  telegramBearer,
} from "./telegramAuth";
import { api } from "./api";
import { mockTelegram } from "./test/telegram";
afterEach(() => {
  clearTelegramSession();
  delete window.Telegram;
  window.history.replaceState({}, "", "/");
});
const session = {
  linked: true,
  token: "hh_tg_fixture",
  expires_at: new Date(Date.now() + 60_000).toISOString(),
};
it("does not restore a token when logout happens during async fingerprinting", async () => {
  mockTelegram();
  let resolve!: (value: ArrayBuffer) => void;
  vi.stubGlobal("crypto", {
    subtle: {
      digest: vi.fn(
        () =>
          new Promise<ArrayBuffer>((done) => {
            resolve = done;
          }),
      ),
    },
  });
  const saving = saveTelegramSession(session);
  clearTelegramSession();
  resolve(new ArrayBuffer(32));
  await expect(saving).rejects.toMatchObject({ name: "AbortError" });
  expect(telegramBearer()).toBe("");
  expect(sessionStorage.getItem("household.telegram.session.v1")).toBeNull();
});
it("re-exchanges once on unauthorized, omits cookies/CSRF and retries the same request", async () => {
  mockTelegram();
  await saveTelegramSession(session);
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ error: { code: "unauthenticated" } }), {
        status: 401,
      }),
    )
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ ...session, token: "hh_tg_renewed" })),
    )
    .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true })));
  vi.stubGlobal("fetch", fetch);
  await expect(api("/query", { type_key: "task" })).resolves.toEqual({
    ok: true,
  });
  expect(fetch).toHaveBeenCalledTimes(3);
  expect(fetch.mock.calls[0][1]).toMatchObject({
    credentials: "omit",
    headers: { Authorization: "Bearer hh_tg_fixture" },
  });
  expect(fetch.mock.calls[0][1].headers).not.toHaveProperty("X-CSRFToken");
  expect(fetch.mock.calls[2][1].headers.Authorization).toBe(
    "Bearer hh_tg_renewed",
  );
  expect(fetch.mock.calls[2][1].body).toBe(fetch.mock.calls[0][1].body);
});
it("does not issue a new server session after logout interrupts cache validation", async () => {
  mockTelegram();
  let resolve!: (value: ArrayBuffer) => void;
  vi.stubGlobal("crypto", {
    subtle: {
      digest: vi.fn(
        () =>
          new Promise<ArrayBuffer>((done) => {
            resolve = done;
          }),
      ),
    },
  });
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const exchange = exchangeTelegramSession();
  clearTelegramSession();
  resolve(new ArrayBuffer(32));
  await expect(exchange).rejects.toMatchObject({ name: "AbortError" });
  expect(fetch).not.toHaveBeenCalled();
});
it("does not send browser cookies on a Mini App launch without the SDK", async () => {
  window.history.replaceState({}, "", "/tg/");
  const fetch = vi
    .fn()
    .mockResolvedValue(new Response(JSON.stringify({ authenticated: false })));
  vi.stubGlobal("fetch", fetch);
  await api("/auth/session");
  expect(fetch.mock.calls[0][1].credentials).toBe("omit");
  expect(fetch.mock.calls[0][1].headers).not.toHaveProperty("X-CSRFToken");
});
it("unlinked launches return a ticket instead of persisting a bearer", async () => {
  mockTelegram();
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ linked: false, ticket: "fixture-ticket" }),
        ),
      ),
  );
  expect(await exchangeTelegramSession(true)).toMatchObject({
    linked: false,
    ticket: "fixture-ticket",
  });
  expect(telegramBearer()).toBe("");
});
