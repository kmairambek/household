import { test, expect } from "@playwright/test";
import { navigate, register } from "./fixtures";

test("register, apply a template, create/edit/archive/undo, and switch households", async ({
  page,
}) => {
  await register(page);
  await page
    .getByRole("checkbox", { name: "Shopping list", exact: true })
    .check();
  await page.getByRole("button", { name: "Add selected spaces" }).click();
  // The overview card can appear while onboarding still saves the theme.
  // Wait for its final navigation before starting the next user flow.
  await expect(
    page.getByRole("heading", {
      name: "Shopping list",
      exact: true,
      level: 1,
    }),
  ).toBeVisible();
  await navigate(page, "Your data");
  await page.getByRole("button", { name: "Add a record", exact: true }).click();
  const editor = page.getByRole("dialog");
  await editor.getByLabel(/^Title/).fill("E2E oat milk");
  await editor.getByRole("button", { name: /^Add / }).click();
  await expect(editor).toBeHidden();
  await page
    .getByRole("button", { name: "Edit E2E oat milk", exact: true })
    .click();
  await editor.getByLabel(/^Title/).fill("E2E oat milk updated");
  await editor.getByRole("button", { name: "Save changes" }).click();
  await page
    .getByRole("button", { name: "Edit E2E oat milk updated", exact: true })
    .click();
  await editor.getByRole("button", { name: "Archive", exact: true }).click();
  await expect(
    page.getByRole("cell", { name: "E2E oat milk updated", exact: true }),
  ).toHaveCount(0);
  await navigate(page, "Activity");
  await page.getByRole("button", { name: "Undo", exact: true }).first().click();
  await navigate(page, "Your data");
  await expect(
    page.getByRole("cell", { name: "E2E oat milk updated", exact: true }),
  ).toBeVisible();
  const original = page.url().match(/\/h\/([^/]+)/)![1];
  await navigate(page, "Household");
  await page
    .getByLabel("Create another household", { exact: true })
    .fill("E2E weekend cabin");
  await page
    .getByRole("button", { name: "Create household", exact: true })
    .click();
  await expect(page).not.toHaveURL(new RegExp(original));
  await page.getByRole("button", { name: "Start empty", exact: true }).click();
  await navigate(page, "Household");
  await page
    .getByRole("button", { name: "Switch household", exact: true })
    .click();
  await expect(page).toHaveURL(new RegExp(original));
  await navigate(page, "Your data");
  await expect(
    page.getByRole("cell", { name: "E2E oat milk updated", exact: true }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("cell", { name: "E2E oat milk updated", exact: true }),
  ).toBeVisible();
});
