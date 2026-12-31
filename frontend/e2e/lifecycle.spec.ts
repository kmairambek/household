import { test, expect } from "@playwright/test";
import { navigate, register } from "./fixtures";
test("household deletion requires proof and can be restored while the account has no live household", async ({
  page,
}) => {
  const identity = await register(page);
  await page.getByRole("button", { name: "Start empty", exact: true }).click();
  const householdPath = page.url().match(/\/h\/([^/]+)/)![1];
  await navigate(page, "Your account");
  const download = page.waitForEvent("download");
  await page
    .getByRole("button", { name: "Export my data", exact: true })
    .click();
  expect((await download).suggestedFilename()).toMatch(/\.zip$/);
  await navigate(page, "Household");
  await page.getByText("Delete this household", { exact: true }).click();
  const deleteButton = page.getByRole("button", {
    name: "Delete household",
    exact: true,
  });
  await expect(deleteButton).toBeDisabled();
  await page
    .getByLabel(`Type “${identity.household}” to confirm`, { exact: true })
    .fill(identity.household);
  await page
    .getByLabel("Current password", { exact: true })
    .fill(identity.password);
  await deleteButton.click();
  await expect(
    page.getByRole("heading", {
      name: "Recently deleted households",
      exact: true,
    }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Restore", exact: true }).click();
  await page
    .getByLabel("Current password", { exact: true })
    .fill(identity.password);
  await page
    .getByRole("button", { name: "Confirm restoration", exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(householdPath));
  await expect(
    page.getByRole("button", { name: "Start empty", exact: true }),
  ).toBeVisible();
});
