import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { navigate, register } from "./fixtures";

const save = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();
const fits = async (page: Page) =>
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    ),
  ).toBe(true);

test("creates, changes, removes and restores a purpose with no assistant and no template", async ({
  page,
}) => {
  const assistantCalls: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/agent/turn"))
      assistantCalls.push(request.url());
  });
  await register(page);
  await page.getByRole("button", { name: "Start empty", exact: true }).click();

  // A collection with its page.
  await page
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  await page.getByLabel("What do you want to keep?").fill("House plants");
  await page.getByLabel("What is one entry called?").fill("Plant");
  await save(page, "Add a field");
  await page.getByLabel("Field", { exact: true }).nth(1).fill("Watered");
  await page.getByLabel("Kind of value").nth(1).selectOption("date");
  await save(page, "Add a field");
  await page.getByLabel("Field", { exact: true }).nth(2).fill("Room");
  await page.getByLabel("Kind of value").nth(2).selectOption("choice");
  await page.getByLabel("Choices, one per line").fill("Kitchen\nBedroom");
  await page.getByRole("button", { name: "leaf", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await fits(page);
  await page.setViewportSize({ width: 1280, height: 720 });
  await save(page, "Create collection");
  const heading = (name: string) =>
    page.getByRole("heading", { name, level: 1, exact: true });
  await expect(heading("House plants")).toBeVisible();

  // An entry only its author sees.
  await page.getByLabel(/^Name/).fill("Fern");
  await page
    .getByLabel("Watered", { exact: true })
    .fill(new Date().toISOString().slice(0, 10));
  await page
    .getByRole("combobox", { name: "Room", exact: true })
    .selectOption("Kitchen");
  await page
    .getByRole("combobox", { name: "Who can see this entry" })
    .selectOption("private");
  await save(page, "Add plant");
  await expect(
    page.getByRole("cell", { name: "Fern", exact: true }),
  ).toBeVisible();

  // Rename a field, keep a used choice, add another.
  await navigate(page, "Your data");
  await save(page, "Edit House plants");
  await page.getByLabel("Field", { exact: true }).nth(2).fill("Place");
  await page.getByLabel("Choices, one per line").fill("Bedroom\nBalcony");
  await save(page, "Save changes");
  await expect(page.getByRole("alert")).toContainText(
    "Saved entries use Kitchen",
  );
  await page
    .getByLabel("Choices, one per line")
    .fill("Balcony\nBedroom\nKitchen");
  await save(page, "Save changes");
  await expect(page.getByRole("columnheader", { name: "Place" })).toBeVisible();
  await expect(
    page.getByRole("cell", { name: "Kitchen", exact: true }),
  ).toBeVisible();

  // A reminder.
  await navigate(page, "Reminders");
  await save(page, "New reminder");
  await page.getByLabel("Name", { exact: true }).fill("Water the plants");
  await page.getByLabel("Days of notice").fill("2");
  await save(page, "Save reminder");
  await expect(page.getByText("2 days before Watered")).toBeVisible();

  // A second page, removed and brought back.
  await navigate(page, "New page");
  await page.getByLabel("Page title").fill("Green corner");
  await save(page, "Add block");
  await save(page, "Save page");
  await expect(heading("Green corner")).toBeVisible();
  await save(page, "Edit page");
  await save(page, "Remove page");
  await save(page, "Remove page");
  await expect(
    page
      .getByRole("navigation", { name: "Main navigation" })
      .getByRole("button", { name: "Green corner" }),
  ).toHaveCount(0);
  await navigate(page, "Removed items");
  await save(page, "Bring back Green corner");
  await expect(page.getByText("Brought back Green corner.")).toBeVisible();
  await expect(
    page
      .getByRole("navigation", { name: "Main navigation" })
      .getByRole("button", { name: "Green corner", exact: true }),
  ).toBeVisible();
  await navigate(page, "Green corner");
  await expect(heading("Green corner")).toBeVisible();

  // The whole purpose goes and returns with its entry.
  await navigate(page, "Your data");
  await save(page, "Edit House plants");
  await save(page, "Remove collection");
  await expect(
    page.getByText(/Water the plants, .*Green corner|Green corner/).first(),
  ).toBeVisible();
  await save(page, "Remove collection");
  await expect(page.getByText("What would you like to keep")).toBeVisible();
  await navigate(page, "Removed items");
  // The collection and its page have the same name; the page is restored with what it needs.
  const back = page.getByRole("button", {
    name: "Bring back House plants",
    exact: true,
  });
  await expect(back).toHaveCount(2);
  await page
    .getByText("also brings back House plants")
    .locator("xpath=ancestor::*[contains(@class,'management-row')]")
    .getByRole("button", { name: "Bring back House plants", exact: true })
    .click();
  await expect(back).toHaveCount(0);
  await navigate(page, "House plants");
  await expect(
    page.getByRole("cell", { name: "Fern", exact: true }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await fits(page);
  expect(assistantCalls).toEqual([]);
});
