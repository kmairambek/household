import { afterEach, expect, it } from "vitest";
import { isTelegram, parseTelegramStart, telegramLink } from "./telegram";
import { parseRoute, routePath } from "./routing";
import { mockTelegram } from "./test/telegram";
afterEach(() => {
  delete window.Telegram;
  window.history.replaceState({}, "", "/");
});
const household = "cbf5c9f7-8c58-42c8-82a5-ff274d35584d";
it("uses known start grammar and rejects malformed suffixes", () => {
  expect(parseTelegramStart(`rec_${household}_r_groceries`)).toEqual({
    householdId: household,
    view: "record:r_groceries",
  });
  expect(parseTelegramStart(`rem_${household}`)).toEqual({
    householdId: household,
    view: "reminders",
  });
  expect(parseTelegramStart(`h_${household}_unexpected`)).toEqual({});
  expect(parseTelegramStart(`rem_${household}_unexpected`)).toEqual({});
  expect(parseTelegramStart("tpl")).toEqual({ view: "templates" });
  expect(parseTelegramStart("link_secret")).toEqual({});
  expect(parseTelegramStart("inv_secret-token")).toEqual({
    invite: "secret-token",
  });
  expect(parseTelegramStart("rec_../../admin")).toEqual({});
});
it("preserves Mini App entry across navigation and reload routes", () => {
  mockTelegram();
  window.history.replaceState({}, "", "/tg/");
  expect(isTelegram()).toBe(true);
  expect(routePath(household, "templates")).toBe(
    `/tg/h/${household}/templates`,
  );
  expect(parseRoute(`/tg/h/${household}/record/r_book`).view).toBe(
    "record:r_book",
  );
  expect(telegramLink("family_bot", "household", "inv_code")).toBe(
    "https://t.me/family_bot/household?startapp=inv_code",
  );
  expect(telegramLink("../bad", "household", "inv_code")).toBe("");
});
