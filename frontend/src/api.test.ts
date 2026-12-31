import { beforeEach, expect, it, vi } from "vitest";
import { api, APIError, setActiveHousehold } from "./api";
beforeEach(() => {
  setActiveHousehold(null);
  document.cookie = "csrftoken=csrf-proof";
});
it("sends CSRF and active household with same-origin session credentials", async () => {
  const fetcher = vi
    .fn()
    .mockResolvedValue(new Response(JSON.stringify({ ok: true })));
  vi.stubGlobal("fetch", fetcher);
  setActiveHousehold("h-one");
  await api("/changes", { value: 1 });
  expect(fetcher).toHaveBeenCalledWith(
    "/api/changes",
    expect.objectContaining({
      method: "POST",
      credentials: "same-origin",
      body: '{"value":1}',
      headers: expect.objectContaining({
        "X-CSRFToken": "csrf-proof",
        "X-Household-ID": "h-one",
      }),
    }),
  );
});
it("passes raw audio and cancellation, clearing household header after sign out", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response("{}"));
  vi.stubGlobal("fetch", fetcher);
  const audio = new Blob(["audio"], { type: "audio/wav" });
  const abort = new AbortController();
  await api("/agent/transcribe", audio, abort.signal);
  const options = fetcher.mock.calls[0][1];
  expect(options.body).toBe(audio);
  expect(options.signal).toBe(abort.signal);
  expect(options.headers["Content-Type"]).toBe("audio/wav");
  expect(options.headers["X-Household-ID"]).toBeUndefined();
});
it("preserves HTTP error status and safe server message", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "version_conflict",
            message: "Reload before changing this record.",
          },
        }),
        { status: 409 },
      ),
    ),
  );
  await expect(api("/changes", {})).rejects.toMatchObject({
    status: 409,
    message: "Reload before changing this record.",
  });
  await expect(api("/changes", {})).rejects.toBeInstanceOf(APIError);
});
it("says to wait when too many requests were refused without a code", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(new Response("slow down", { status: 429 })),
  );
  await expect(api("/auth/register", {})).rejects.toMatchObject({
    status: 429,
    code: "rate_limited",
  });
});
it("preserves structured error code and parameters for localized messages", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "invalid_record",
            message: "Bad amount",
            params: { field: "price", kind: "money" },
          },
        }),
        { status: 422 },
      ),
    ),
  );
  await expect(api("/changes", {})).rejects.toMatchObject({
    code: "invalid_record",
    params: { field: "price", kind: "money" },
  });
});
it("rejects a late response from a previous household before exposing its data", async () => {
  let finish: (value: Response) => void = () => {};
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    ),
  );
  setActiveHousehold("private-home");
  const pending = api("/state");
  setActiveHousehold("another-home");
  finish(new Response(JSON.stringify({ private: "record" })));
  await expect(pending).rejects.toMatchObject({ code: "household_changed" });
});
it("blocks every network mutation while offline", async () => {
  vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  await expect(api("/changes", {})).rejects.toMatchObject({
    code: "offline_read_only",
  });
  expect(fetcher).not.toHaveBeenCalled();
});
