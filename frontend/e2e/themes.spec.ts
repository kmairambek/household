import { test, expect } from "@playwright/test";
import { navigate, register } from "./fixtures";
test("mobile onboarding applies two templates and preserves accessible theme preferences", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await register(page);
  await page
    .getByRole("checkbox", { name: "Shopping list", exact: true })
    .check();
  await page
    .getByRole("checkbox", { name: "Birthdays and contacts", exact: true })
    .check();
  await page.getByRole("radio", { name: "Ocean", exact: true }).check();
  await page
    .getByRole("button", { name: "Add selected spaces", exact: true })
    .click();
  await expect(page.locator(".app")).toHaveCSS("--accent", "#075f72");
  await navigate(page, "Appearance");
  await page
    .getByRole("combobox", { name: "My theme mode", exact: true })
    .selectOption("dark");
  await expect(page.locator(".app")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator(".app")).toHaveCSS("--accent", "#93d8e5");
  await page.reload();
  await expect(page.locator(".app")).toHaveAttribute("data-theme", "dark");
  await expect(
    page.getByRole("radio", { name: "Ocean", exact: true }),
  ).toBeChecked();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await navigate(page, "Template gallery");
  await expect(
    page.getByRole("checkbox", { name: "Shopping list", exact: true }),
  ).toBeDisabled();
  await expect(
    page.getByRole("checkbox", { name: "Birthdays and contacts", exact: true }),
  ).toBeDisabled();
  await page.screenshot({
    path: "test-results/mobile-gallery-dark.png",
    animations: "disabled",
    fullPage: false,
  });
});
