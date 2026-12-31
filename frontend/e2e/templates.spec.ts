import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { navigate, register } from "./fixtures";

const press = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();
const heading = (page: Page, name: string) =>
  page.getByRole("heading", { name, level: 1, exact: true });

test("one family gives its setup to another, which adds it twice and takes it back", async ({
  page,
  browser,
}, info) => {
  await register(page);
  await page.getByRole("checkbox", { name: "Films to watch" }).check();
  await page.getByRole("checkbox", { name: "Include example records" }).check();
  await press(page, "Add selected spaces");
  await expect(heading(page, "Films")).toBeVisible();
  await expect(page.getByText("A Trip to the Moon").first()).toBeVisible();

  await navigate(page, "Template gallery");
  // The same template again, under a name of its own.
  await page.getByRole("checkbox", { name: "Films to watch" }).check();
  await page
    .getByLabel("Name for another “Films to watch” (optional)")
    .fill("Kids");
  await press(page, "Add selected spaces");
  await expect(heading(page, "Films · Kids")).toBeVisible();

  await navigate(page, "Template gallery");
  await press(page, "Make a template");
  await page.getByLabel("Name of the template").fill("Film evenings");
  await page
    .getByRole("group", { name: "Pages" })
    .getByRole("checkbox", { name: "Films", exact: true })
    .check();
  await press(page, "See what will be in the file");
  const inside = page.getByRole("region", { name: "In this file" });
  await expect(inside).toContainText("Collection: Films");
  await expect(inside).toContainText("Page: Films");
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    press(page, "Save the file"),
  ]);
  expect(download.suggestedFilename()).toBe("film_evenings.household.json");
  const path = info.outputPath("setup.json");
  await download.saveAs(path);
  expect(await readFile(path, "utf8")).not.toContain("Trip to the Moon");

  const theirs = await browser.newContext();
  const other = await theirs.newPage();
  await other.setViewportSize({ width: 390, height: 844 });
  await register(other);
  await other.getByLabel("Choose a template file").setInputFiles(path);
  const preview = other.getByRole("region", { name: "What this file adds" });
  await expect(preview).toContainText("Film evenings");
  await expect(preview).toContainText("Status (To watch, Watching, Watched)");
  const wide = await other.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(wide).toBeLessThanOrEqual(0);
  await press(other, "Add to our household");
  await expect(heading(other, "Films")).toBeVisible();
  await expect(other.getByText("A Trip to the Moon")).toHaveCount(0);

  await navigate(other, "Activity");
  await expect(other.getByText("Added a template from a file")).toBeVisible();
  await press(other, "Undo");
  await expect(
    other.getByText("Added a template from a file").first(),
  ).toBeVisible();
  await navigate(other, "Overview");
  await expect(other.getByRole("button", { name: "Films" })).toHaveCount(0);
  await theirs.close();
});
