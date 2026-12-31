import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { navigate, register } from "./fixtures";

const press = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();

async function collection(
  page: Page,
  plural: string,
  label: string,
  fields: [name: string, kind: string, more?: () => Promise<unknown>][],
) {
  await page.getByLabel("What do you want to keep?").fill(plural);
  await page.getByLabel("What is one entry called?").fill(label);
  for (const [index, [name, kind, more]] of fields.entries()) {
    await press(page, "Add a field");
    await page
      .getByLabel("Field", { exact: true })
      .nth(index + 1)
      .fill(name);
    await page
      .getByLabel("Kind of value")
      .nth(index + 1)
      .selectOption(kind);
    await more?.();
  }
  await press(page, "Create collection");
  await expect(
    page.getByRole("heading", { name: plural, level: 1, exact: true }),
  ).toBeVisible();
}

test("points entries to people and other entries, with tags, a web address and limits", async ({
  page,
}) => {
  const identity = await register(page);
  await press(page, "Start empty");
  await page
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  // A child or a pet needs no account. They are an entry others point to.
  await collection(page, "People", "Person", []);
  await page.getByLabel(/^Name/).fill("Mia");
  await press(page, "Add person");
  await expect(
    page.getByRole("cell", { name: "Mia", exact: true }),
  ).toBeVisible();

  await navigate(page, "Your data");
  await press(page, "New collection");
  await collection(page, "Lessons", "Lesson", [
    [
      "Learner",
      "record",
      () =>
        page
          .getByLabel(/^Collection to choose from/)
          .selectOption({ label: "People" }),
    ],
    ["Driver", "member"],
    ["Topics", "tags"],
    ["Material", "link"],
    [
      "Effort",
      "number",
      async () => {
        await page.getByLabel("Lowest value").fill("1");
        await page.getByLabel("Highest value").fill("5");
      },
    ],
  ]);
  await page.getByLabel(/^Name/).fill("Piano");
  await page.getByLabel(/^Learner/).selectOption({ label: "Mia" });
  await page.getByLabel(/^Driver/).selectOption({ label: identity.name });
  await page.getByLabel(/^Topics/).fill("scales, left hand,");
  await page.getByLabel(/^Topics/).press("Enter");
  await page.getByLabel(/^Material/).fill("https://example.org/piano");
  await page.getByLabel(/^Effort/).fill("9");
  await press(page, "Add lesson");
  // The browser refuses what is out of range before anything is sent.
  await expect(page.getByRole("cell", { name: "Piano" })).toHaveCount(0);
  await page.getByLabel(/^Effort/).fill("4");
  await press(page, "Add lesson");
  const row = page.getByRole("row", { name: /Piano/ });
  await expect(row).toContainText("Mia");
  await expect(row).toContainText(identity.name);
  await expect(row.locator(".tag")).toHaveText(["scales", "left hand"]);
  const link = row.getByRole("link", { name: "example.org/piano" });
  await expect(link).toHaveAttribute("href", "https://example.org/piano");
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(page.getByLabel(/^Learner/)).toHaveValue("");
  await expect(page.locator(".record-form .tag")).toHaveCount(0);

  // Search finds a tag and says where it was.
  await navigate(page, "Search");
  await page.getByRole("searchbox").fill("left hand");
  await page
    .getByRole("main")
    .getByRole("button", { name: "Search", exact: true })
    .click();
  await expect(page.locator(".search-result")).toContainText(
    "Topics: scales, left hand",
  );

  // A chart by learner, and a filter that chooses the entry by its name.
  await navigate(page, "Lessons");
  await press(page, "Edit page");
  await press(page, "Add block");
  await page.getByLabel("Block type").selectOption("chart");
  await page.getByLabel("Group by").selectOption({ label: "Learner" });
  await press(page, "Add filter");
  const filter = page.locator(".filter-row select");
  await filter.nth(0).selectOption({ label: "Learner" });
  await filter.nth(1).selectOption("eq");
  await filter.nth(2).selectOption({ label: "Mia" });
  await press(page, "Save page");
  await expect(page.locator(".data-chart")).toContainText("Mia");

  // Removing the collection others point to keeps what they saved, and only stops asking.
  await navigate(page, "Your data");
  await page.locator(".collection-tabs").getByText("People").click();
  await press(page, "Edit People");
  await press(page, "Remove collection");
  await expect(page.getByText(/Lessons/).last()).toBeVisible();
  await press(page, "Remove collection");
  await navigate(page, "Lessons");
  await expect(row).toContainText("scales");
  await expect(page.getByLabel(/^Learner/)).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  // The side menu slides away first.
  await expect
    .poll(() =>
      page.evaluate(
        () => document.documentElement.scrollWidth - window.innerWidth,
      ),
    )
    .toBeLessThanOrEqual(1);
});
