import { test, expect } from "@playwright/test";
import { register, signInitData, telegramSDK } from "./fixtures";
test("Telegram-origin iframe can authenticate with cookie-free bearer requests", async ({
  browser,
  baseURL,
}) => {
  const web = await browser.newContext({ baseURL });
  const owner = await web.newPage();
  const identity = await register(owner);
  await owner.getByRole("button", { name: "Start empty", exact: true }).click();
  const context = await browser.newContext({
    baseURL,
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await context.addCookies(await web.cookies());
  const devtools = await context.newCDPSession(page);
  await devtools.send("Network.setCookieControls", {
    enableThirdPartyCookieRestriction: true,
  });
  // The fixture parent is public-origin but the disposable app is on loopback.
  // Grant that browser permission; framing/CSP/cookie enforcement remains on.
  await context.grantPermissions(["local-network-access"], {
    origin: "https://web.telegram.org",
  });
  await telegramSDK(
    page,
    signInitData({
      id: Date.now() + 1,
      first_name: "Iframe Tester",
      language_code: "en",
    }),
  );
  await page.route("https://web.telegram.org/a/", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: `<html><body style="margin:0"><iframe title="Household Mini App" src="${baseURL}/tg/" style="width:390px;height:844px;border:0" allow="microphone"></iframe></body></html>`,
    }),
  );
  const requests: Record<string, string>[] = [];
  page.on("request", async (request) => {
    if (new URL(request.url()).pathname === "/api/state")
      requests.push(await request.allHeaders());
  });
  await page.goto("https://web.telegram.org/a/");
  const app = page.frameLocator('iframe[title="Household Mini App"]');
  await app.getByLabel("Username", { exact: true }).fill(identity.username);
  await app.getByLabel("Password", { exact: true }).fill(identity.password);
  await app
    .getByRole("button", { name: "Link my account", exact: true })
    .click();
  await expect(
    app.getByRole("navigation", { name: "Telegram navigation" }),
  ).toBeVisible();
  await expect.poll(() => requests.length).toBeGreaterThan(0);
  expect(
    requests.every(
      (headers) =>
        headers.authorization?.startsWith("Bearer hh_tg_") &&
        !headers.cookie &&
        !headers["x-csrftoken"],
    ),
  ).toBe(true);
  await context.close();
  await web.close();
});
