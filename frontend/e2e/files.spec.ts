import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { navigate, register, signInitData, telegramSDK } from "./fixtures";

const press = (page: Page, name: string) =>
  page.getByRole("button", { name, exact: true }).click();
const photo = {
  name: "IMG_0001.HEIC",
  mimeType: "image/heic",
  // A picture as an iPhone saves it, with a location inside.
  buffer: readFileSync(
    new URL("../../tests/files/photo.heic", import.meta.url),
  ),
};
const pdf = {
  name: "contract.pdf",
  mimeType: "application/pdf",
  buffer: Buffer.from(
    "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n",
  ),
};
// The harmless file every scanner reports. Split here, so that nobody's scanner reports this test.
const alarm = {
  name: "alarm.txt",
  mimeType: "text/plain",
  buffer: Buffer.from(
    [
      "X5O!P%@AP[4\\PZX54(P^)7CC)7}$",
      "EICAR-STANDARD-",
      "ANTIVIRUS-TEST-FILE!$H+H*",
    ].join(""),
  ),
};

/** A second of a moving square, recorded by the browser itself. */
async function clip(page: Page) {
  const bytes = await page.evaluate(async () => {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 160;
    const brush = canvas.getContext("2d")!;
    const recorder = new MediaRecorder(canvas.captureStream(20), {
      mimeType: "video/webm",
    });
    const parts: Blob[] = [];
    recorder.ondataavailable = (event) => parts.push(event.data);
    recorder.start();
    for (let step = 0; step < 24; step++) {
      brush.fillStyle = step % 2 ? "#276749" : "#d69e2e";
      brush.fillRect(0, 0, 160, 160);
      await new Promise((resolve) => setTimeout(resolve, 45));
    }
    await new Promise((resolve) => {
      recorder.onstop = resolve;
      recorder.stop();
    });
    return Array.from(new Uint8Array(await new Blob(parts).arrayBuffer()));
  });
  return {
    name: "clip.webm",
    mimeType: "video/webm",
    buffer: Buffer.from(bytes),
  };
}
const drawn = (page: Page, selector: string) =>
  expect
    .poll(() =>
      page
        .locator(selector)
        .first()
        .evaluate((image: HTMLImageElement) => image.naturalWidth),
    )
    .toBeGreaterThan(0);

async function album(page: Page) {
  await press(page, "Start empty");
  await page
    .getByRole("main")
    .getByRole("button", { name: "New collection", exact: true })
    .click();
  await page.getByLabel("What do you want to keep?").fill("Trips");
  await page.getByLabel("What is one entry called?").fill("Trip");
  await press(page, "Add a field");
  await page.getByLabel("Field", { exact: true }).nth(1).fill("Pictures");
  await page.getByLabel("Kind of value").nth(1).selectOption("file");
  for (const kind of ["sound recordings", "PDF", "text and CSV"])
    await page.getByLabel(kind, { exact: true }).uncheck();
  await press(page, "Create collection");
  await expect(
    page.getByRole("heading", { name: "Trips", level: 1, exact: true }),
  ).toBeVisible();
}

test("keeps photos and videos in entries and shows them as a gallery", async ({
  page,
}) => {
  await register(page);
  await album(page);
  await page.getByLabel(/^Name/).fill("Lake");
  const chooser = page.getByLabel("Add files to Pictures");
  await chooser.setInputFiles([photo, await clip(page)]);
  await expect(page.locator(".record-form .file-list li")).toHaveCount(2);
  await press(page, "Add trip");

  const tile = page.locator(".gallery button");
  await expect(tile).toHaveCount(1);
  await drawn(page, ".gallery img");
  await expect(page.locator(".record-form .file-list li")).toHaveCount(0);
  await tile.click();
  const viewer = page.getByRole("dialog", { name: "Lake" });
  await drawn(page, ".file-stage img");
  await page.keyboard.press("ArrowRight");
  await expect
    .poll(() =>
      viewer
        .locator("video")
        .evaluate((video: HTMLVideoElement) => video.readyState),
    )
    .toBeGreaterThan(0);
  const saved = page.waitForEvent("download");
  await viewer.getByRole("link", { name: "Download clip.webm" }).click();
  expect((await saved).suggestedFilename()).toBe("clip.webm");
  await viewer.getByRole("button", { name: "Open the entry" }).click();

  // Another kind of file is refused by the field, and the form keeps what was written.
  const form = page.getByRole("dialog");
  await form.getByLabel("Add files to Pictures").setInputFiles(pdf);
  await form.getByRole("button", { name: "Save changes" }).click();
  await expect(form.getByRole("alert")).toContainText(
    "“Pictures” does not take this kind of file.",
  );
  await form.getByRole("button", { name: "Remove contract.pdf" }).click();
  await form.getByRole("button", { name: "Remove IMG_0001.HEIC" }).click();
  await form.getByRole("button", { name: "Save changes" }).click();
  await expect(form).toHaveCount(0);

  // On a phone the gallery stays inside the screen.
  await press(page, "Close assistant");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".gallery video")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);

  // What was taken out still takes room, until an owner decides otherwise.
  await navigate(page, "Removed items");
  await expect(page.getByText(/1 removed file still takes/)).toBeVisible();
  await press(page, "Delete removed files for good");
  await press(page, "Delete removed files for good");
  await expect(page.getByText(/removed file still takes/)).toHaveCount(0);
});

test("keeps other files beside an entry and refuses a dangerous one", async ({
  page,
}) => {
  await register(page);
  await album(page);
  await page.getByLabel(/^Name/).fill("Lake");
  await press(page, "Add trip");
  await page.locator(".gallery button").click();
  const editor = page.getByRole("dialog");
  await editor.getByLabel("Upload a file").setInputFiles([alarm, pdf]);
  await expect(editor.getByRole("alert")).toContainText(
    "rejected by the security scanner",
  );
  await editor.getByRole("button", { name: "Open contract.pdf" }).click();
  const viewer = page.getByRole("dialog", { name: "contract.pdf" });
  await expect(viewer.locator("iframe")).toBeVisible();
  const [tab] = await Promise.all([
    page.context().waitForEvent("page"),
    viewer.getByRole("link", { name: "Open in a new tab" }).click(),
  ]);
  expect(new URL(tab.url() || "about:blank").pathname).toMatch(
    /^\/api\/files\/file_[0-9a-f]{32}\/view$|^blank$/,
  );
  await tab.close();
  await page.keyboard.press("Escape");
  await expect(viewer).toHaveCount(0);
  await expect(editor).toBeVisible();
  await editor.getByRole("button", { name: "Remove contract.pdf" }).click();
  await expect(
    editor.getByRole("button", { name: "Open contract.pdf" }),
  ).toHaveCount(0);
});

test("shows pictures inside Telegram, where no cookie signs them in", async ({
  browser,
}) => {
  const web = await browser.newContext();
  const first = await web.newPage();
  const identity = await register(first);
  await album(first);
  await first.getByLabel(/^Name/).fill("Lake");
  await first.getByLabel("Add files to Pictures").setInputFiles(photo);
  await expect(first.locator(".record-form .file-list li")).toHaveCount(1);
  await press(first, "Add trip");
  await expect(first.locator(".gallery button")).toHaveCount(1);

  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
  });
  const page = await context.newPage();
  await telegramSDK(
    page,
    signInitData({ id: Date.now(), first_name: "Tester", language_code: "en" }),
  );
  await page.goto("/tg/");
  await page.getByLabel("Username", { exact: true }).fill(identity.username);
  await page.getByLabel("Password", { exact: true }).fill(identity.password);
  await press(page, "Link my account");
  await expect(
    page.getByRole("navigation", { name: "Telegram navigation" }),
  ).toBeVisible();
  await press(page, "Spaces");
  await page
    .getByRole("button", { name: /^Trips/ })
    .last()
    .click();
  await drawn(page, ".gallery img");
  const source = await page.locator(".gallery img").getAttribute("src");
  expect(source).toContain("?ticket=");
  await context.close();
  await web.close();
});
