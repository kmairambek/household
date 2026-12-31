import { test, expect } from "@playwright/test";
test("Caddy isolates Telegram framing and blocks every public metrics alias", async ({
  request,
}) => {
  const web = await request.get("/");
  expect(web.headers()["x-frame-options"]).toBe("DENY");
  expect(web.headers()["content-security-policy"]).toContain(
    "frame-ancestors 'none'",
  );
  const mini = await request.get("/tg/");
  expect(mini.headers()["x-frame-options"]).toBeUndefined();
  expect(mini.headers()["content-security-policy"]).toContain(
    "frame-ancestors https://web.telegram.org",
  );
  expect(await mini.text()).toContain(
    "https://telegram.org/js/telegram-web-app.js?63",
  );
  for (const path of [
    "/api/metrics",
    "/api/metrics/",
    "/api/metrics?x=1",
    "/api/metrics/?x=1",
  ])
    expect((await request.get(path)).status(), path).toBe(403);
});
