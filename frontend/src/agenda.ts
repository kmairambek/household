import type { RecordItem } from "./types";
export function localDate(value: Date, timezone: string) {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(value);
  return `${parts.find((p) => p.type === "year")!.value}-${parts.find((p) => p.type === "month")!.value}-${parts.find((p) => p.type === "day")!.value}`;
}
export function agendaRows(
  rows: RecordItem[],
  field: string,
  timezone: string,
  yearly = false,
  now = new Date(),
) {
  const today = localDate(now, timezone);
  const end = new Date(`${today}T00:00:00Z`);
  end.setUTCDate(end.getUTCDate() + 30);
  const until = end.toISOString().slice(0, 10);
  return rows
    .flatMap((record) => {
      const value = record.body.data[field];
      if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(value))
        return [];
      let date =
        value.length === 10 ? value : localDate(new Date(value), timezone);
      if (yearly) {
        const monthDay = date.slice(5, 10);
        const occurrence = (year: number) => {
          const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
          return `${year}-${monthDay === "02-29" && !leap ? "02-28" : monthDay}`;
        };
        date = occurrence(Number(today.slice(0, 4)));
        if (date < today) date = occurrence(Number(today.slice(0, 4)) + 1);
      }
      return date >= today && date < until ? [{ date, record }] : [];
    })
    .sort(
      (a, b) =>
        a.date.localeCompare(b.date) ||
        a.record.key.localeCompare(b.record.key),
    );
}
