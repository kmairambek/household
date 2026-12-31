import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { navigate, register } from "./fixtures";

const ROWS = 3000;

test("imports years of entries at once, pages through them, exports them all and takes them back", async ({
  page,
}) => {
  await register(page);
  await page.getByRole("button", { name: "Start empty", exact: true }).click();
  await page
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  await page.getByLabel("What do you want to keep?").fill("Readings");
  await page.getByLabel("What is one entry called?").fill("Reading");
  await page
    .getByRole("button", { name: "Create collection", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Readings", level: 1, exact: true }),
  ).toBeVisible();

  await navigate(page, "Your data");
  // Longer than the ordinary limit of one request, as a real export from another app is.
  const lines = Array.from(
    { length: ROWS },
    (_, n) => `Reading ${String(n).padStart(4, "0")} ${"morning ".repeat(12)}`,
  );
  await page.getByLabel("Choose CSV").setInputFiles({
    name: "readings.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(["Name", ...lines].join("\n")),
  });
  await page
    .getByRole("button", { name: "Import records", exact: true })
    .click();
  await expect(page.getByText(`Imported ${ROWS} records.`)).toBeVisible();

  const rows = page.locator(".component tbody tr");
  await expect(rows).toHaveCount(100);
  await expect(page.getByText(`Showing 100 of ${ROWS} records.`)).toBeVisible();
  const more = page.getByRole("button", { name: "Show more", exact: true });
  await more.click();
  await expect(rows).toHaveCount(200);
  await more.click();
  await expect(rows).toHaveCount(300);
  await expect(page.getByText("Reading 0299 morning")).toBeVisible();

  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV", exact: true }).click();
  const text = await readFile(await (await saved).path(), "utf8");
  expect(text.trim().split("\n")).toHaveLength(ROWS + 1);

  await navigate(page, "Activity");
  await page.getByRole("button", { name: "Undo", exact: true }).first().click();
  await navigate(page, "Your data");
  await expect(page.locator(".component tbody tr")).toHaveCount(0);
  await expect(page.getByText("No readings yet")).toBeVisible();
});
