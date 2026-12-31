import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { navigate, register } from "./fixtures";

const press = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();
const daysAgo = (days: number) =>
  new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);

test("a reminder comes back every few days until somebody does it", async ({
  page,
}) => {
  // The worker looks for due reminders once a minute.
  test.setTimeout(150_000);
  await register(page);
  await press(page, "Start empty");
  await page
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  await page.getByLabel("What do you want to keep?").fill("House plants");
  await page.getByLabel("What is one entry called?").fill("Plant");
  await press(page, "Add a field");
  await page.getByLabel("Field", { exact: true }).nth(1).fill("Watered");
  await page.getByLabel("Kind of value").nth(1).selectOption("date");
  await press(page, "Create collection");
  await expect(
    page.getByRole("heading", { name: "House plants", level: 1, exact: true }),
  ).toBeVisible();
  for (const [name, days] of [
    ["Fern", 7],
    ["Cactus", 1],
  ] as const) {
    await page.getByLabel(/^Name/).fill(name);
    await page.getByLabel("Watered").fill(daysAgo(days));
    await press(page, "Add plant");
    await expect(page.getByRole("cell", { name, exact: true })).toBeVisible();
  }

  await navigate(page, "Reminders");
  await press(page, "New reminder");
  await page.getByLabel("Name", { exact: true }).fill("Water");
  await page.getByLabel(/^When/).selectOption("every");
  await page.getByLabel("Repeat every").fill("3");
  await page.getByLabel("Hours, days or longer").selectOption("day");
  await press(page, "Save reminder");
  await expect(page.getByText(/every 3 days after Watered/)).toBeVisible();

  // One reminder for the fern, although two turns were missed. None for the cactus.
  const done = page.getByRole("button", { name: "Done: Fern", exact: true });
  await expect(async () => {
    await page.reload();
    await expect(done).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 100_000, intervals: [3_000] });
  await expect(page.getByRole("button", { name: /^Done:/ })).toHaveCount(1);
  await done.click();
  await expect(page.getByText(/^Done\. Next reminder: /)).toBeVisible();
  await expect(done).toHaveCount(0);

  // It was an ordinary change of the entry, so it can be taken back.
  await navigate(page, "Activity");
  await expect(page.getByText("Marked a reminder as done")).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).first().click();
  await navigate(page, "Reminders");
  await expect(done).toBeVisible();
});
