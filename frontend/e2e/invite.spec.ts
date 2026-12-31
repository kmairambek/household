import { test, expect } from "@playwright/test";
import { navigate, register, signInitData, telegramSDK } from "./fixtures";
test("a signed Telegram invitation creates a passwordless member and offers safe web-access setup", async ({
  browser,
}) => {
  const ownerContext = await browser.newContext();
  const owner = await ownerContext.newPage();
  await register(owner);
  await owner.getByRole("button", { name: "Start empty", exact: true }).click();
  const household = owner.url().match(/\/h\/([^/]+)/)![1];
  await navigate(owner, "Household");
  await owner
    .getByRole("button", { name: "Create invitation", exact: true })
    .click();
  const invitation = await owner
    .getByRole("textbox", { name: "Your invitation link", exact: true })
    .inputValue();
  const token = new URL(invitation).searchParams.get("invite")!;
  await expect(
    owner.getByRole("textbox", {
      name: "Telegram invitation link",
      exact: true,
    }),
  ).toHaveValue(new RegExp(`startapp=inv_${token}`));
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await telegramSDK(
    page,
    signInitData(
      { id: Date.now() + 2, first_name: "Invited Member", language_code: "en" },
      `inv_${token}`,
    ),
  );
  await page.goto("/tg/");
  await expect(
    page.getByRole("textbox", { name: "Your name", exact: true }),
  ).toHaveValue("Invited Member");
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  await page
    .getByRole("button", { name: "Join household", exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(`/tg/h/${household}/`));
  await page
    .getByRole("button", { name: "Set a password", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Set a password", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Set a password", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole("navigation", { name: "Telegram navigation" }),
  ).toBeVisible();
  await page.screenshot({
    path: "test-results/telegram-mobile-account.png",
    fullPage: false,
  });
  await context.close();
  await ownerContext.close();
});
