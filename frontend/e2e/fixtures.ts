import { createHmac, randomUUID } from "node:crypto";
import { expect, type Page } from "@playwright/test";

// This fixture token is accepted only when the isolated server is configured
// with the same token. Production has no test endpoint or signature bypass.
export const fixtureBotToken =
  process.env.E2E_TELEGRAM_BOT_TOKEN ||
  "123456789:AAFixtureOnlyNeverUseWithRealTelegram123456";

export function signInitData(
  user: {
    id: number;
    first_name: string;
    username?: string;
    language_code?: string;
  },
  startParam = "",
  authDate = Math.floor(Date.now() / 1000),
) {
  const params = new URLSearchParams({
    auth_date: String(authDate),
    query_id: randomUUID(),
    user: JSON.stringify(user),
    ...(startParam ? { start_param: startParam } : {}),
  });
  const check = [...params.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => `${key}=${value}`)
    .join("\n");
  const secret = createHmac("sha256", "WebAppData")
    .update(fixtureBotToken)
    .digest();
  params.set("hash", createHmac("sha256", secret).update(check).digest("hex"));
  return params.toString();
}

export const testIdentity = () => ({
  username: `e2e_${randomUUID().replaceAll("-", "").slice(0, 20)}`,
  password: `Fixture-${randomUUID()}`,
  name: "Browser Tester",
  household: "E2E family",
});

export async function register(page: Page, identity = testIdentity()) {
  await page.goto("/");
  await page
    .getByRole("button", { name: "New here? Create your household" })
    .click();
  await page.getByLabel("Your name", { exact: true }).fill(identity.name);
  await page
    .getByLabel("Household name", { exact: true })
    .fill(identity.household);
  await page.getByLabel("Username", { exact: true }).fill(identity.username);
  await page.getByLabel("Password", { exact: true }).fill(identity.password);
  await page
    .getByRole("button", { name: "Create account & household" })
    .click();
  await expect(page).toHaveURL(/\/h\/[^/]+\//);
  return identity;
}

export async function navigate(page: Page, name: string) {
  const menu = page.getByRole("button", {
    name: "Open navigation",
    exact: true,
  });
  if (await menu.isVisible()) await menu.click();
  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  const direct = navigation.getByRole("button", { name, exact: true });
  if (await direct.count()) await direct.click();
  else {
    await navigation.getByRole("button", { name: "More", exact: true }).click();
    await page
      .getByRole("main")
      .getByRole("button", { name, exact: true })
      .click();
  }
}

export async function telegramSDK(page: Page, initData: string) {
  // Only the external SDK script is replaced. All application/API traffic is real.
  await page.route(
    "https://telegram.org/js/telegram-web-app.js*",
    async (route) => {
      await route.fulfill({ contentType: "application/javascript", body: "" });
    },
  );
  await page.addInitScript(
    ({ data }) => {
      const events = new Map<string, Set<() => void>>();
      const button = () => ({
        isVisible: false,
        show() {
          this.isVisible = true;
        },
        hide() {
          this.isVisible = false;
        },
        onClick() {},
        offClick() {},
        setText() {},
        setParams() {},
        enable() {},
        disable() {},
        showProgress() {},
        hideProgress() {},
      });
      Object.assign(window, {
        Telegram: {
          WebApp: {
            initData: data,
            initDataUnsafe: {},
            colorScheme: "light",
            themeParams: {
              bg_color: "#ffffff",
              text_color: "#172f2a",
              button_color: "#00695c",
              button_text_color: "#ffffff",
            },
            viewportStableHeight: 844,
            safeAreaInset: { top: 0, right: 0, bottom: 16, left: 0 },
            contentSafeAreaInset: { top: 0, right: 0, bottom: 0, left: 0 },
            BackButton: button(),
            MainButton: button(),
            HapticFeedback: {
              notificationOccurred() {},
              impactOccurred() {},
              selectionChanged() {},
            },
            ready() {},
            expand() {},
            setHeaderColor() {},
            setBackgroundColor() {},
            openLink() {},
            close() {},
            onEvent(name: string, callback: () => void) {
              if (!events.has(name)) events.set(name, new Set());
              events.get(name)!.add(callback);
            },
            offEvent(name: string, callback: () => void) {
              events.get(name)?.delete(callback);
            },
          },
        },
      });
    },
    { data: initData },
  );
}
