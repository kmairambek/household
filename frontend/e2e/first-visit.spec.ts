import { expect, test } from "@playwright/test";
import { testIdentity } from "./fixtures";

/** Read from the server's log. Only a server without any account has one, so this runs before the rest. */
const code = process.env.E2E_SETUP_CODE || "";

test("the first person sets up a closed server with the code from its log", async ({
  page,
  browser,
}) => {
  test.skip(!code, "Needs a new server that is closed to strangers");
  const identity = testIdentity();
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Set up your household" }),
  ).toBeVisible();
  await page.getByLabel(/^Setup code/).fill("AAAA-BBBB-CCCC");
  await page.getByLabel("Your name", { exact: true }).fill(identity.name);
  await page
    .getByLabel("Household name", { exact: true })
    .fill(identity.household);
  await page.getByLabel("Username", { exact: true }).fill(identity.username);
  await page.getByLabel("Password", { exact: true }).fill(identity.password);
  await page.getByLabel("Time zone").fill("Asia/Bishkek");
  await page.getByLabel("Currency").selectOption("KGS");
  const create = page.getByRole("button", {
    name: "Create account & household",
  });
  await create.click();
  await expect(page.getByRole("alert")).toContainText("not the setup code");
  await page.getByLabel(/^Setup code/).fill(code.toLowerCase());
  await create.click();
  await expect(page).toHaveURL(/\/h\/[^/]+\//);
  await page.getByRole("button", { name: "Start empty", exact: true }).click();

  await page
    .getByRole("navigation", { name: "Main navigation" })
    .getByRole("button", { name: "More", exact: true })
    .click();
  await page
    .getByRole("main")
    .getByRole("button", { name: "This installation" })
    .click();
  await expect(page.getByRole("heading", { name: /^Version / })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Reminders and deliveries" }),
  ).toBeVisible();

  // The door closes behind the first person.
  const stranger = await browser.newPage();
  await stranger.goto("/");
  await expect(
    stranger.getByRole("heading", { name: "Welcome back" }),
  ).toBeVisible();
  await expect(stranger.getByLabel(/^Setup code/)).toHaveCount(0);
  await expect(
    stranger.getByRole("button", { name: /Create your household/ }),
  ).toHaveCount(0);
  await stranger.close();
});
