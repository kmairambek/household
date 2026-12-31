import { expect, it } from "vitest";
import { resolveLocale, applyLocale } from "./i18n";
import { formatValue, formatDate } from "./utils";
import { state, type } from "./test/fixtures";
it("resolves personal, household, browser, and installation language in order", () => {
  expect(resolveLocale("ru", "en", ["en", "ru"], "en", ["en"])).toBe("ru");
  expect(resolveLocale("", "ru", ["en", "ru"], "en", ["en"])).toBe("ru");
  expect(resolveLocale("", "", ["en", "ru"], "en", ["ru-RU"])).toBe("ru");
  expect(resolveLocale("ky", "", ["en", "ru"], "en", ["de"])).toBe("en");
});
it("formats date-only values without timezone shifts and uses household currency", () => {
  applyLocale("en");
  const household = {
    ...state.household,
    timezone: "America/Los_Angeles",
    currency: "KGS",
  };
  expect(formatDate("2026-09-06", household)).toContain("Sep 6, 2026");
  expect(formatValue(type.body.fields[2], "12.30", household)).toContain(
    "12.30",
  );
  expect(formatValue(type.body.fields[2], "12.30", household)).toContain("KGS");
  expect(formatValue(undefined, false, household)).toBe("No");
});
it("renders Russian plurals and restores the document language", () => {
  applyLocale("ru");
  expect(document.documentElement.lang).toBe("ru");
  expect(document.documentElement.dir).toBe("ltr");
  expect(formatValue(undefined, true, state.household)).toBe("Да");
  applyLocale("en");
});
it("converts household-zone datetime inputs and rejects nonexistent DST times", async () => {
  const { dateTimeInput, dateTimeValue } = await import("./utils");
  expect(dateTimeInput("2026-09-06T06:30:00Z", "Asia/Bishkek")).toBe(
    "2026-09-06T12:30:00",
  );
  expect(dateTimeValue("2026-09-06T12:30", "Asia/Bishkek")).toBe(
    "2026-09-06T06:30:00.000Z",
  );
  expect(() => dateTimeValue("2026-03-08T02:30", "America/New_York")).toThrow();
});
