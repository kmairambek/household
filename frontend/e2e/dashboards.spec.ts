import { test, expect } from "@playwright/test";
import { navigate, register } from "./fixtures";

test("build a monthly total, recent transactions and swipeable daily chart without AI; one undo restores home", async ({
  page,
}) => {
  await register(page);
  await page.getByRole("checkbox", { name: "Budget", exact: true }).check();
  await page.getByRole("button", { name: "Add selected spaces" }).click();
  await expect(
    page.getByRole("heading", { name: "Budget", level: 1, exact: true }),
  ).toBeVisible();
  await navigate(page, "Your data");
  await page.getByRole("button", { name: "Add a record", exact: true }).click();
  const recordEditor = page.getByRole("dialog");
  await recordEditor.getByLabel(/^Title/).fill("Dashboard fixture purchase");
  await recordEditor.getByLabel("Amount", { exact: true }).fill("42.50");
  await recordEditor
    .getByLabel("Date", { exact: true })
    .fill(new Date().toISOString().slice(0, 10));
  await recordEditor.getByRole("button", { name: /^Add / }).click();
  await expect(recordEditor).toBeHidden();
  await navigate(page, "Connections");
  await page
    .getByRole("combobox", { name: "Connection", exact: true })
    .selectOption("disabled");
  await page
    .getByRole("button", { name: "Save assistant settings", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Save assistant settings", exact: true }),
  ).toBeEnabled();
  await navigate(page, "Overview");
  await page.getByRole("button", { name: "Edit page", exact: true }).click();
  const editor = page.getByRole("region", { name: "Page editor" });
  await editor
    .getByLabel("Page title", { exact: true })
    .fill("Monthly spending");
  await editor.getByRole("button", { name: "Add block", exact: true }).click();
  await editor.getByLabel("Block title", { exact: true }).fill("Monthly total");
  await editor
    .getByRole("combobox", { name: "Calculation", exact: true })
    .selectOption("sum");
  await editor
    .getByRole("combobox", { name: "Period", exact: true })
    .selectOption("this_month");
  await editor.getByLabel("Swipe strip name").fill("spending");
  await editor.getByRole("button", { name: "Add block", exact: true }).click();
  await editor
    .getByLabel("Block title", { exact: true })
    .fill("Recent transactions");
  await editor
    .getByRole("combobox", { name: "Block type", exact: true })
    .selectOption("list");
  await editor
    .getByRole("listbox", { name: "Visible fields", exact: true })
    .selectOption(["amount", "date"]);
  await editor
    .getByRole("combobox", { name: "Sort by", exact: true })
    .selectOption("date");
  await editor.getByLabel("Newest or largest first").check();
  await editor.getByLabel("Maximum displayed rows").fill("5");
  await editor.getByRole("button", { name: "Add block", exact: true }).click();
  await editor
    .getByLabel("Block title", { exact: true })
    .fill("Daily spending");
  await editor
    .getByRole("combobox", { name: "Block type", exact: true })
    .selectOption("chart");
  await editor
    .getByRole("combobox", { name: "Calculation", exact: true })
    .selectOption("sum");
  await editor
    .getByRole("combobox", { name: "Period", exact: true })
    .selectOption("this_month");
  await editor
    .getByRole("combobox", { name: "Group by", exact: true })
    .selectOption("date");
  await editor.getByLabel("Swipe strip name").fill("spending");
  await expect(
    editor.getByRole("img", { name: "Daily spending" }),
  ).toBeVisible();
  const commit = page.waitForResponse(
    (r) => r.url().endsWith("/api/changes") && r.request().method() === "POST",
  );
  await editor.getByRole("button", { name: "Save page", exact: true }).click();
  const response = await commit;
  expect(response.status()).toBe(200);
  expect(
    response
      .request()
      .postDataJSON()
      .operations.map((op: { op: string }) => op.op),
  ).toEqual(["query.save", "query.save", "query.save", "ui.put_page"]);
  await expect(editor).toBeHidden();
  await expect(
    page.getByRole("heading", { name: "Monthly spending", level: 1 }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Household assistant", exact: true })
    .click();
  await expect(page.locator(".metric-value")).toHaveText("$42.50");
  await expect(page.locator(".compact-record-list")).toContainText(
    "Dashboard fixture purchase",
  );
  await page.setViewportSize({ width: 390, height: 844 });
  const rail = page.locator(".rail-track");
  await expect(rail.locator(".component")).toHaveCount(2);
  expect(await rail.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(
    true,
  );
  await page.getByRole("button", { name: "Next block", exact: true }).click();
  await expect
    .poll(() => rail.evaluate((el) => el.scrollLeft))
    .toBeGreaterThan(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: test.info().outputPath("dashboard-mobile.png"),
    fullPage: true,
  });
  await navigate(page, "Activity");
  await page.getByRole("button", { name: "Undo", exact: true }).first().click();
  await navigate(page, "Overview");
  await expect(
    page.getByRole("heading", { name: "Monthly spending", level: 1 }),
  ).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Edit page", exact: true }),
  ).toBeVisible();
});
