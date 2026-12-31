import { APIError } from "./api";
import i18n, { t } from "./i18n";
import type { FieldDef, RecordItem, State } from "./types";
export const errorText = (error: unknown) =>
  error instanceof APIError
    ? t(`errors.${error.code}`, {
        ...error.params,
        defaultValue: error.message,
      })
    : error instanceof TypeError
      ? t("errors.request_failed")
      : error instanceof Error
        ? error.message
        : t("errors.unexpected", {
            defaultValue: t("utils.something_went_wrong"),
          });
export function formatDate(
  value: string,
  household?: State["household"],
  time = false,
) {
  if (!value) return "—";
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  const date = new Date(dateOnly ? value + "T12:00:00Z" : value);
  if (!Number.isFinite(date.getTime())) return value;
  return new Intl.DateTimeFormat(i18n.language, {
    dateStyle: "medium",
    ...(time ? { timeStyle: "short" as const } : {}),
    timeZone: dateOnly ? "UTC" : household?.timezone || "UTC",
  }).format(date);
}
export function formatValue(
  field: FieldDef | undefined,
  value: unknown,
  household?: State["household"],
): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean")
    return t(value ? "common.yes" : "common.no", {
      defaultValue: value ? t("utils.yes") : t("utils.no"),
    });
  if (field?.kind === "date" || field?.kind === "datetime")
    return formatDate(String(value), household, field.kind === "datetime");
  if (field?.kind === "money") {
    const number = Number(value);
    return Number.isFinite(number)
      ? new Intl.NumberFormat(i18n.language, {
          style: "currency",
          currency: household?.currency || "USD",
        }).format(number)
      : String(value);
  }
  if (Array.isArray(value)) return value.join(", ") || "—";
  if (field?.kind === "link")
    return String(value)
      .replace(/^https:\/\/(www\.)?/, "")
      .replace(/\/$/, "");
  if (typeof value === "number")
    return new Intl.NumberFormat(i18n.language).format(value);
  return String(value);
}
/** Someone who deleted their account has no name left, and their entries stay. */
export const personName = (state: State, key: unknown) =>
  state.members?.find((person) => person.key === key)?.name ||
  t("field.former_member");
/** One value of an entry in words, including people and other entries it points to. */
export function entryText(field: FieldDef, record: RecordItem, state: State) {
  const value = record.body.data[field.key];
  if (record.unseen?.includes(field.key)) return t("field.unseen");
  if (field.kind === "record") return record.titles?.[field.key] ?? "—";
  if (field.kind === "member") return value ? personName(state, value) : "—";
  if (field.kind === "file") {
    const files = record.files?.[field.key] ?? [];
    return files.length === 1
      ? files[0].filename
      : files.length
        ? t("file.count", { count: files.length })
        : "—";
  }
  return formatValue(field, value, state.household);
}
export const format = (value: unknown) => formatValue(undefined, value);
export function relativeDay(value: string, household: State["household"]) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: household.timezone || "UTC",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const get = (kind: string) => parts.find((part) => part.type === kind)!.value;
  const today = Date.parse(
    `${get("year")}-${get("month")}-${get("day")}T12:00:00Z`,
  );
  const due = Date.parse(value.slice(0, 10) + "T12:00:00Z");
  return Number.isFinite(due)
    ? new Intl.RelativeTimeFormat(i18n.language, { numeric: "auto" }).format(
        Math.round((due - today) / 86400000),
        "day",
      )
    : value;
}

export function dateTimeInput(value: string, timeZone = "UTC") {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const get = (type: string) => parts.find((part) => part.type === type)!.value;
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}:${get("second")}`;
}
export function dateTimeValue(value: string, timeZone = "UTC") {
  const target = value.length === 16 ? value + ":00" : value;
  const naive = Date.parse(target + "Z");
  let instant = naive;
  for (let attempt = 0; attempt < 4; attempt++) {
    const observed = Date.parse(
      dateTimeInput(new Date(instant).toISOString(), timeZone) + "Z",
    );
    const offset = naive - observed;
    if (!offset) return new Date(instant).toISOString();
    instant += offset;
  }
  throw new APIError(t("errors.invalid_record"), 422, "invalid_record");
}

export function moneyInput(value: string): string {
  const parts = new Intl.NumberFormat(i18n.language).formatToParts(1234.5);
  const decimal = parts.find((part) => part.type === "decimal")?.value || ".";
  const group = parts.find((part) => part.type === "group")?.value;
  let normalized = value.trim();
  if (group) normalized = normalized.split(group).join("");
  if (decimal !== ".") normalized = normalized.replace(decimal, ".");
  return normalized;
}
