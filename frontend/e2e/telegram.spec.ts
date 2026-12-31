import { test, expect } from "@playwright/test";
import { register, signInitData, telegramSDK } from "./fixtures";

test("signed Mini App launch links an account and uses bearer sessions", async ({
  browser,
}) => {
  const web = await browser.newContext();
  const webPage = await web.newPage();
  const identity = await register(webPage);
  await webPage
    .getByRole("button", { name: "Start empty", exact: true })
    .click();
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
  });
  // A browser cookie exists for this origin, but Mini App traffic must omit it.
  await context.addCookies(await web.cookies());
  const page = await context.newPage();
  await telegramSDK(
    page,
    signInitData({
      id: Date.now(),
      first_name: "Telegram Tester",
      language_code: "en",
    }),
  );
  const authenticatedRequests: {
    auth?: string;
    cookie?: string;
    csrf?: string;
  }[] = [];
  page.on("request", async (request) => {
    if (new URL(request.url()).pathname === "/api/state") {
      const headers = await request.allHeaders();
      authenticatedRequests.push({
        auth: headers.authorization,
        cookie: headers.cookie,
        csrf: headers["x-csrftoken"],
      });
    }
  });
  await page.goto("/tg/");
  await page.getByLabel("Username", { exact: true }).fill(identity.username);
  await page.getByLabel("Password", { exact: true }).fill(identity.password);
  await page
    .getByRole("button", { name: "Link my account", exact: true })
    .click();
  await expect(
    page.getByRole("navigation", { name: "Telegram navigation" }),
  ).toBeVisible();
  await expect.poll(() => authenticatedRequests.length).toBeGreaterThan(0);
  expect(
    authenticatedRequests.every(
      (request) =>
        request.auth?.startsWith("Bearer hh_tg_") &&
        !request.cookie &&
        !request.csrf,
    ),
  ).toBe(true);
  await page.reload();
  await expect(
    page.getByRole("navigation", { name: "Telegram navigation" }),
  ).toBeVisible();
  expect(
    await page.evaluate(() =>
      navigator.serviceWorker.getRegistrations().then((items) => items.length),
    ),
  ).toBe(0);
  await context.close();
  await web.close();
});
