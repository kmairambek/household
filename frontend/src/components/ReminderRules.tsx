import { useState } from "react";
import { Bell, Plus } from "lucide-react";
import { t } from "../i18n";
import { errorText } from "../utils";
import { makeKey } from "../configuration";
import { ConfirmRemove } from "./ConfirmRemove";
import {
  describeRepeat,
  mostNotice,
  newRepeat,
  RepeatFields,
  startsOf,
} from "./RepeatFields";
import type { Mutate, ReminderRule, Resource, State, TypeDef } from "../types";

const schedules: ReminderRule["schedule"][] = [
  "date",
  "every",
  "yearly",
  "weekly",
  "relative",
];
const audiences: ReminderRule["recipients"][] = ["self", "adults", "household"];
const days = [0, 1, 2, 3, 4, 5, 6];
const weekday = (day: number) =>
  // 5 January 2026 was a Monday.
  new Intl.DateTimeFormat(document.documentElement.lang || "en", {
    weekday: "short",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(2026, 0, 5 + day)));

export function ReminderRules({
  state,
  mutate,
}: {
  state: State;
  mutate: Mutate;
}) {
  const [editing, setEditing] = useState<{
    key: string;
    rule: ReminderRule;
    fresh: boolean;
    seen?: number;
  } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const types = state.resources.filter(
    (r) => r.kind === "type",
  ) as Resource<TypeDef>[];
  const rules = state.resources.filter(
    (r) => r.kind === "workflow",
  ) as Resource<ReminderRule>[];
  const shown = (key: string) =>
    (types.find((type) => type.key === key)?.body.fields ?? []).filter(
      (f) => !f.hidden,
    );
  const dates = (key: string) => shown(key).filter((f) => f.kind === "date");
  /** The fields a schedule can count from. */
  const starts = (key: string, schedule: ReminderRule["schedule"]) =>
    schedule === "every" ? startsOf(shown(key), "day") : dates(key);
  const run: Mutate = async (ops, summary, seen) => {
    setBusy(true);
    setError("");
    try {
      await mutate(ops, summary, seen);
      setEditing(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const put = (key: string, rule: ReminderRule, seen?: number) =>
    run(
      [{ op: "workflow.put", key, definition: rule }],
      t("reminder.saved", { name: rule.label }),
      seen,
    );
  const start = () => {
    const type = types.find((r) => dates(r.key).length) ?? types[0];
    const field = dates(type.key)[0]?.key ?? null;
    setEditing({
      key: makeKey("", "reminder"),
      fresh: true,
      rule: {
        label: "",
        type_key: type.key,
        schedule: field ? "date" : "weekly",
        date_field: field,
        days_before: field ? 1 : 0,
        offset_days: 0,
        weekdays: field ? [] : [0],
        recipients: "household",
        enabled: true,
        every: null,
      },
    });
  };
  const describe = (rule: ReminderRule) => {
    const type = types.find((r) => r.key === rule.type_key)?.body;
    const field = type?.fields.find((f) => f.key === rule.date_field)?.label;
    const repeat = rule.schedule === "every" && rule.every;
    const when = repeat
      ? `every_${repeat.entries === "newest" ? "newest" : repeat.date_means}`
      : rule.schedule;
    return `${type?.plural ?? ""} · ${t(`reminder.when_${when}`, {
      when: repeat ? describeRepeat(repeat) : "",
      field,
      count: rule.days_before,
      offset: rule.offset_days,
      days: rule.weekdays.map(weekday).join(", "),
    })} · ${t(`reminder.to_${rule.recipients}`)}`;
  };
  const rule = editing?.rule;
  const notice =
    rule?.schedule === "every" && rule.every ? mostNotice(rule.every) : 365;
  const update = (values: Partial<ReminderRule>) =>
    setEditing((now) => now && { ...now, rule: { ...now.rule, ...values } });
  const choose = (typeKey: string, schedule: ReminderRule["schedule"]) => {
    const wanted = starts(typeKey, schedule).length ? schedule : "every";
    const next = starts(typeKey, wanted).length ? wanted : "weekly";
    const fields = starts(typeKey, next);
    const every =
      next === "every" ? { ...newRepeat(), ...rule?.every } : undefined;
    if (every) {
      if (!startsOf(shown(typeKey), every.unit).length) every.unit = "day";
      if (!dates(typeKey).some((f) => f.key === every.until_field))
        every.until_field = null;
    }
    update({
      every: every ?? null,
      days_before: every
        ? Math.min(
            rule?.schedule === "every" ? rule.days_before : 0,
            mostNotice(every),
          )
        : (rule?.days_before ?? 0),
      type_key: typeKey,
      schedule: next,
      date_field:
        next === "weekly"
          ? null
          : fields.some((f) => f.key === rule?.date_field)
            ? rule!.date_field
            : fields[0].key,
      weekdays:
        next === "weekly" ? (rule?.weekdays.length ? rule.weekdays : [0]) : [],
      offset_days: next === "relative" ? rule?.offset_days || 7 : 0,
    });
  };
  return (
    <section className="panel settings-panel reminder-rules">
      <div className="editor-toolbar">
        <h2>{t("reminder.rules")}</h2>
        {!editing && types.length > 0 && (
          <button className="button secondary" onClick={start}>
            <Plus size={16} />
            {t("reminder.new")}
          </button>
        )}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!types.length && <p>{t("reminder.need_collection")}</p>}
      {editing && rule ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void put(
              editing.key,
              { ...rule, label: rule.label.trim() },
              editing.seen,
            );
          }}
        >
          <div className="editor-fields">
            <label className="field">
              {t("reminder.name")}
              <input
                required
                maxLength={100}
                value={rule.label}
                onChange={(e) => update({ label: e.target.value })}
              />
            </label>
            <label className="field">
              {t("recordeditor.collection")}
              <select
                value={rule.type_key}
                onChange={(e) => choose(e.target.value, rule.schedule)}
              >
                {types.map((type) => (
                  <option key={type.key} value={type.key}>
                    {type.body.plural}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              {t("reminder.schedule")}
              <select
                value={rule.schedule}
                onChange={(e) =>
                  choose(
                    rule.type_key,
                    e.target.value as ReminderRule["schedule"],
                  )
                }
              >
                {schedules
                  .filter(
                    (s) => s === "weekly" || starts(rule.type_key, s).length,
                  )
                  .map((s) => (
                    <option key={s} value={s}>
                      {t(`reminder.schedule_${s}`)}
                    </option>
                  ))}
              </select>
            </label>
            {rule.schedule === "weekly" ? (
              <fieldset className="field weekdays">
                <legend>{t("reminder.days")}</legend>
                {days.map((day) => (
                  <label className="check-label" key={day}>
                    <input
                      type="checkbox"
                      checked={rule.weekdays.includes(day)}
                      onChange={(e) =>
                        update({
                          weekdays: e.target.checked
                            ? [...rule.weekdays, day].sort()
                            : rule.weekdays.filter((d) => d !== day),
                        })
                      }
                    />
                    {weekday(day)}
                  </label>
                ))}
              </fieldset>
            ) : rule.schedule === "every" && rule.every ? (
              <RepeatFields
                rule={{ ...rule, every: rule.every }}
                fields={shown(rule.type_key)}
                onChange={update}
              />
            ) : (
              <>
                <label className="field">
                  {t("reminder.date_field")}
                  <select
                    value={rule.date_field ?? ""}
                    onChange={(e) => update({ date_field: e.target.value })}
                  >
                    {dates(rule.type_key).map((f) => (
                      <option key={f.key} value={f.key}>
                        {f.label}
                      </option>
                    ))}
                  </select>
                </label>
                {rule.schedule === "relative" && (
                  <label className="field">
                    {t("reminder.offset")}
                    <input
                      type="number"
                      required
                      min={-365}
                      max={365}
                      value={rule.offset_days}
                      onChange={(e) =>
                        update({ offset_days: Number(e.target.value) })
                      }
                    />
                  </label>
                )}
              </>
            )}
            {rule.schedule !== "weekly" && notice > 0 && (
              <label className="field">
                {t("reminder.days_before")}
                <input
                  type="number"
                  required
                  min={0}
                  max={notice}
                  value={rule.days_before}
                  onChange={(e) =>
                    update({ days_before: Number(e.target.value) })
                  }
                />
              </label>
            )}
            <label className="field">
              {t("reminder.recipients")}
              <select
                value={rule.recipients}
                onChange={(e) =>
                  update({
                    recipients: e.target.value as ReminderRule["recipients"],
                  })
                }
              >
                {audiences.map((name) => (
                  <option key={name} value={name}>
                    {t(`reminder.to_${name}`)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="button-row">
            <button
              className="button primary"
              disabled={
                busy || (rule.schedule === "weekly" && !rule.weekdays.length)
              }
            >
              {t("reminder.save")}
            </button>
            <button
              type="button"
              className="button text"
              onClick={() => setEditing(null)}
            >
              {t("editor.cancel")}
            </button>
            {!editing.fresh && (
              <ConfirmRemove
                label={t("reminder.remove")}
                detail={t("reminder.remove_detail")}
                names={[]}
                busy={busy}
                onConfirm={() =>
                  void run(
                    [
                      {
                        op: "config.archive",
                        kind: "workflow",
                        key: editing.key,
                      },
                    ],
                    t("remove.done", { name: rule.label }),
                  )
                }
              />
            )}
          </div>
        </form>
      ) : (
        <div className="management-list">
          {rules.map((item) => (
            <div className="management-row" key={item.key}>
              <Bell size={18} />
              <div className="grow">
                <strong>{item.body.label}</strong>
                <small>{describe(item.body)}</small>
              </div>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={item.body.enabled}
                  disabled={busy}
                  onChange={(e) =>
                    void put(
                      item.key,
                      { ...item.body, enabled: e.target.checked },
                      item.version,
                    )
                  }
                />
                {t("reminder.on")}
              </label>
              <button
                className="button text"
                disabled={busy}
                aria-label={t("reminder.edit_named", { name: item.body.label })}
                onClick={() =>
                  setEditing({
                    key: item.key,
                    rule: item.body,
                    fresh: false,
                    seen: item.version,
                  })
                }
              >
                {t("data.edit")}
              </button>
            </div>
          ))}
          {types.length > 0 && !rules.length && <p>{t("reminder.none")}</p>}
        </div>
      )}
    </section>
  );
}
