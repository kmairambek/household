import { t } from "../i18n";
import type { FieldDef, ReminderRule, Repeat } from "../types";

const units: Repeat["unit"][] = ["hour", "day", "week", "month", "year"];
const days = { hour: 0, day: 1, week: 7, month: 28, year: 365 };
/** Notice must be shorter than the time between two reminders. */
export const mostNotice = (every: Repeat) =>
  Math.max(0, Math.min(365, every.count * days[every.unit] - 1));

/** Dates that can start a repeating reminder. Counting hours needs to know the hour. */
export const startsOf = (fields: FieldDef[], unit: Repeat["unit"]) =>
  fields.filter(
    (f) => f.kind === "datetime" || (f.kind === "date" && unit !== "hour"),
  );

export const newRepeat = (): Repeat => ({
  count: 1,
  unit: "week",
  time: null,
  date_means: "last",
  entries: "each",
  until_field: null,
});

/** "every 3 days at 20:00" */
export const describeRepeat = (every: Repeat) => {
  const when =
    every.count === 1
      ? t(`repeat.each_${every.unit}`)
      : t(`repeat.every_${every.unit}`, { count: every.count });
  return every.time ? t("repeat.at", { when, time: every.time }) : when;
};

export function RepeatFields({
  rule,
  fields,
  onChange,
}: {
  rule: ReminderRule & { every: Repeat };
  fields: FieldDef[];
  onChange: (values: Partial<ReminderRule>) => void;
}) {
  const { every } = rule;
  const set = (values: Partial<Repeat>) => {
    const next = { ...every, ...values };
    if (next.unit === "hour") next.time = null;
    if (next.entries === "newest")
      Object.assign(next, { date_means: "last", until_field: null });
    const starts = startsOf(fields, next.unit);
    onChange({
      every: next,
      days_before: Math.min(rule.days_before, mostNotice(next)),
      date_field: starts.some((f) => f.key === rule.date_field)
        ? rule.date_field
        : (starts[0]?.key ?? null),
    });
  };
  const ends = fields.filter(
    (f) => f.kind === "date" && f.key !== rule.date_field,
  );
  const about =
    every.entries === "newest" ? "newest" : (every.date_means as string);
  return (
    <>
      <label className="field">
        {t("repeat.entries")}
        <select
          value={every.entries}
          onChange={(e) =>
            set({ entries: e.target.value as Repeat["entries"] })
          }
        >
          {(["each", "newest"] as const).map((value) => (
            <option key={value} value={value}>
              {t(`repeat.entries_${value}`)}
            </option>
          ))}
        </select>
      </label>
      <div className="repeat-step">
        <label className="field">
          {t("repeat.count")}
          <input
            type="number"
            required
            min={1}
            max={366}
            value={every.count || ""}
            onChange={(e) => set({ count: Number(e.target.value) })}
          />
        </label>
        <div className="field">
          <select
            aria-label={t("repeat.unit")}
            value={every.unit}
            onChange={(e) => set({ unit: e.target.value as Repeat["unit"] })}
          >
            {units
              .filter((unit) => startsOf(fields, unit).length)
              .map((unit) => (
                <option key={unit} value={unit}>
                  {t(`repeat.unit_${unit}`, { count: every.count })}
                </option>
              ))}
          </select>
        </div>
      </div>
      <label className="field">
        {t("reminder.date_field")}
        <select
          value={rule.date_field ?? ""}
          onChange={(e) =>
            onChange({
              date_field: e.target.value,
              every: {
                ...every,
                until_field:
                  every.until_field === e.target.value
                    ? null
                    : every.until_field,
              },
            })
          }
        >
          {startsOf(fields, every.unit).map((f) => (
            <option key={f.key} value={f.key}>
              {f.label}
            </option>
          ))}
        </select>
      </label>
      {every.entries === "each" && (
        <label className="field">
          {t("repeat.date_means")}
          <select
            value={every.date_means}
            onChange={(e) =>
              set({ date_means: e.target.value as Repeat["date_means"] })
            }
          >
            {(["last", "next"] as const).map((value) => (
              <option key={value} value={value}>
                {t(`repeat.date_means_${value}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      {every.unit !== "hour" && (
        <label className="field">
          {t("repeat.time")}
          <input
            type="time"
            value={every.time ?? ""}
            onChange={(e) => set({ time: e.target.value || null })}
          />
        </label>
      )}
      {every.entries === "each" && ends.length > 0 && (
        <label className="field">
          {t("repeat.until")}
          <select
            value={every.until_field ?? ""}
            onChange={(e) => set({ until_field: e.target.value || null })}
          >
            <option value="">{t("repeat.no_end")}</option>
            {ends.map((f) => (
              <option key={f.key} value={f.key}>
                {f.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <p className="field-hint repeat-about">{t(`repeat.about_${about}`)}</p>
    </>
  );
}
