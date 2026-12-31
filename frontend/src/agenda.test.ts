import { expect, it } from "vitest";
import { agendaRows } from "./agenda";
import type { RecordItem } from "./types";
const row = (date: string): RecordItem => ({
  key: date,
  kind: "record",
  owner_id: 1,
  body: { type_key: "person", visibility: "household", data: { date } },
});
it("uses household-local day and excludes dates after the next 30 days", () => {
  const result = agendaRows(
    [row("2026-01-01"), row("2026-01-30"), row("2026-01-31")],
    "date",
    "Asia/Bishkek",
    false,
    new Date("2025-12-31T20:00:00Z"),
  );
  expect(result.map((r) => r.date)).toEqual(["2026-01-01", "2026-01-30"]);
});
it("projects birthdays into the next year and maps leap day to February 28", () => {
  expect(
    agendaRows(
      [row("1996-01-05")],
      "date",
      "UTC",
      true,
      new Date("2026-12-20"),
    )[0].date,
  ).toBe("2027-01-05");
  expect(
    agendaRows(
      [row("1996-02-29")],
      "date",
      "UTC",
      true,
      new Date("2027-02-01"),
    )[0].date,
  ).toBe("2027-02-28");
});
