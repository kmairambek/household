import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { navigate, register, testIdentity } from "./fixtures";

const press = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();
const cell = (page: Page, name: string) =>
  page.getByRole("cell", { name, exact: true });
// A page that was just loaded has no menu yet.
const go = async (page: Page, name: string) => {
  await expect(
    page.getByRole("navigation", { name: "Main navigation" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Board games", exact: true }),
  ).toBeVisible();
  await navigate(page, name);
};
const open = async (page: Page, title: string) =>
  page
    .getByRole("row")
    .filter({ has: cell(page, title) })
    .getByRole("button")
    .first()
    .click();

test("two people work at once, undo their own changes and see a page their own way", async ({
  browser,
}) => {
  const first = await (await browser.newContext()).newPage();
  await register(first);
  await press(first, "Start empty");
  await first
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  await first.getByLabel("What do you want to keep?").fill("Board games");
  await first.getByLabel("What is one entry called?").fill("Game");
  await press(first, "Create collection");
  await expect(
    first.getByRole("heading", { name: "Board games", level: 1, exact: true }),
  ).toBeVisible();
  for (const name of ["Chess", "Go"]) {
    await first.getByLabel(/^Name/).fill(name);
    await press(first, "Add game");
    await expect(cell(first, name)).toBeVisible();
  }

  // Someone else joins through an invitation, in their own browser.
  await navigate(first, "Household");
  await press(first, "Create invitation");
  const invitation = new URL(
    await first
      .getByRole("textbox", { name: "Your invitation link", exact: true })
      .inputValue(),
  );
  const second = await (await browser.newContext()).newPage();
  const person = testIdentity();
  await second.goto(invitation.pathname + invitation.search);
  await second.getByLabel("Your name", { exact: true }).fill(person.name);
  await second.getByLabel("Username", { exact: true }).fill(person.username);
  await second.getByLabel("Password", { exact: true }).fill(person.password);
  await press(second, "Create account & join");
  await go(second, "Board games");
  await go(first, "Board games");

  // Both open entries. Different ones are both saved.
  await open(first, "Chess");
  await open(second, "Go");
  const form = (page: Page) => page.getByRole("dialog");
  await form(second).getByLabel(/^Name/).fill("Go 9x9");
  await press(second, "Save changes");
  await expect(cell(second, "Go 9x9")).toBeVisible();
  await form(first).getByLabel(/^Name/).fill("Chess 960");
  await press(first, "Save changes");
  await go(first, "Board games");
  await expect(cell(first, "Chess 960")).toBeVisible();
  await expect(cell(first, "Go 9x9")).toBeVisible();

  // The same entry: the later save is refused and says which one, and nothing is lost.
  await second.reload();
  await go(second, "Board games");
  await open(second, "Chess 960");
  await expect(form(second).getByLabel(/^Name/)).toHaveValue("Chess 960");
  await open(first, "Chess 960");
  await form(first).getByLabel(/^Name/).fill("Fast chess");
  await press(first, "Save changes");
  await go(first, "Board games");
  await expect(cell(first, "Fast chess")).toBeVisible();
  await second.waitForTimeout(6000);
  await form(second).getByLabel(/^Name/).fill("Slow chess");
  await press(second, "Save changes");
  await expect(form(second).getByRole("alert")).toContainText(
    "Fast chess: someone saved a newer version",
  );

  // Undo my own older change although someone else has worked since.
  // Closing the form is enough to see the newer entry.
  await press(second, "Close editor");
  await expect(cell(second, "Fast chess")).toBeVisible();
  await go(second, "Activity");
  await second
    .getByRole("button", { name: "Undo", exact: true })
    .first()
    .click();
  await go(second, "Board games");
  await expect(cell(second, "Go")).toBeVisible();
  await expect(cell(second, "Fast chess")).toBeVisible();

  // One person's view of the page. The other person's stays as it was.
  await press(second, "My view");
  const blocks = second.getByRole("region", {
    name: "Your view of this page",
  });
  await expect(blocks.getByRole("listitem")).toHaveCount(2);
  await blocks
    .getByRole("button", { name: /^Hide / })
    .first()
    .click();
  await second.setViewportSize({ width: 390, height: 844 });
  expect(
    await second.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth + 1,
    ),
  ).toBe(true);
  await second.setViewportSize({ width: 1280, height: 720 });
  await press(second, "Save my view");
  await expect(second.getByText("Hidden blocks: 1.")).toBeVisible();
  await expect(second.locator("section.component")).toHaveCount(1);
  await first.reload();
  await expect(first.locator("section.component")).toHaveCount(2);
  await expect(first.getByText("Hidden blocks:")).toHaveCount(0);
  await press(second, "My view");
  await press(second, "Go back to the shared page");
  await expect(second.locator("section.component")).toHaveCount(2);
});
