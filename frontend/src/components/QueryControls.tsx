import { t } from "../i18n";
import { dateTimeInput, dateTimeValue } from "../utils";
import { groupable, operators, periods } from "../queryGrammar";
import type { Filter, QuerySpec, Scalar } from "../queryGrammar";
import type { FieldDef, State, TypeDef } from "../types";
import { PersonOptions, useEntries } from "./Fields";

const options = (items: FieldDef[]) =>
  items.map((f) => (
    <option value={f.key} key={f.key}>
      {f.label}
    </option>
  ));

/** Choose a person or an entry of another collection, or several of them. */
function PointingValue({
  field,
  filter,
  state,
  onChange,
}: {
  field: FieldDef;
  filter: Filter;
  state: State;
  onChange: (value: Filter["value"]) => void;
}) {
  const several = filter.op === "in";
  const chosen = (
    Array.isArray(filter.value) ? filter.value : [filter.value ?? ""]
  ).map(String);
  const found = useEntries(
    field.type_key ?? "",
    state,
    field.kind === "record",
  );
  const missing = chosen.filter(
    (key) => key && !found.entries.some((entry) => entry.key === key),
  );
  return (
    <>
      <select
        multiple={several}
        value={several ? chosen : chosen[0]}
        onChange={(event) =>
          onChange(
            several
              ? [...event.target.selectedOptions]
                  .map((option) => option.value)
                  .slice(0, 20)
              : event.target.value || null,
          )
        }
      >
        {!several && <option value="">{t("editor.choose")}</option>}
        {field.kind === "member" ? (
          <PersonOptions state={state} selected={chosen[0]} />
        ) : (
          <>
            {missing.map((key) => (
              <option key={key} value={key}>
                {t("field.not_listed")}
              </option>
            ))}
            {found.entries.map((entry) => (
              <option key={entry.key} value={entry.key}>
                {entry.name}
              </option>
            ))}
          </>
        )}
      </select>
      {found.many && (
        <input
          type="search"
          maxLength={200}
          aria-label={t("field.find", { collection: found.type?.body.plural })}
          placeholder={t("field.find", { collection: found.type?.body.plural })}
          value={found.text}
          onChange={(event) => found.setText(event.target.value)}
        />
      )}
    </>
  );
}

export function FilterRows({
  where,
  fields,
  state,
  max,
  onChange,
}: {
  where: Filter[];
  fields: FieldDef[];
  state: State;
  max: number;
  onChange: (where: Filter[]) => void;
}) {
  const changeFilter = (index: number, filter: Filter) =>
    onChange(where.map((p, i) => (i === index ? filter : p)));
  const scalar = (raw: string, field: FieldDef): Scalar =>
    raw === ""
      ? null
      : field.kind === "number"
        ? Number(raw)
        : field.kind === "boolean"
          ? raw === "true"
          : raw;
  return (
    <fieldset>
      <legend>{t("editor.filters")}</legend>
      {where.map((filter, index) => {
        const field = fields.find((f) => f.key === filter.field) ?? fields[0];
        return (
          <div className="filter-row" key={index}>
            <label>
              {t("editor.field")}
              <select
                value={filter.field}
                onChange={(e) =>
                  changeFilter(index, {
                    field: e.target.value,
                    op: "is_empty",
                    value: false,
                  })
                }
              >
                {options(fields)}
              </select>
            </label>
            <label>
              {t("editor.operator")}
              <select
                value={filter.op}
                onChange={(e) =>
                  changeFilter(index, {
                    ...filter,
                    op: e.target.value as Filter["op"],
                    value:
                      e.target.value === "in"
                        ? []
                        : e.target.value === "is_empty"
                          ? true
                          : null,
                  })
                }
              >
                {operators(field.kind).map((op) => (
                  <option key={op} value={op}>
                    {t(`operator.${op}`)}
                  </option>
                ))}
              </select>
            </label>
            {filter.op === "is_empty" ? (
              <label>
                {t("editor.value")}
                <select
                  value={String(filter.value !== false)}
                  onChange={(e) =>
                    changeFilter(index, {
                      ...filter,
                      value: e.target.value === "true",
                    })
                  }
                >
                  <option value="true">{t("editor.empty_value")}</option>
                  <option value="false">{t("editor.not_empty_value")}</option>
                </select>
              </label>
            ) : ["member", "record"].includes(field.kind) &&
              filter.op !== "contains" ? (
              <label>
                {t("editor.value")}
                <PointingValue
                  key={`${field.key}:${filter.op}`}
                  field={field}
                  filter={filter}
                  state={state}
                  onChange={(value) =>
                    changeFilter(index, { ...filter, value })
                  }
                />
              </label>
            ) : filter.op === "in" ? (
              <label>
                {t("editor.one_per_line")}
                <textarea
                  rows={3}
                  value={
                    Array.isArray(filter.value) ? filter.value.join("\n") : ""
                  }
                  onChange={(e) =>
                    changeFilter(index, {
                      ...filter,
                      value: e.target.value
                        .split("\n")
                        .slice(0, 20)
                        .map((v) => scalar(v, field)),
                    })
                  }
                />
              </label>
            ) : field.kind === "choice" || field.kind === "boolean" ? (
              <label>
                {t("editor.value")}
                <select
                  value={String(filter.value ?? "")}
                  onChange={(e) =>
                    changeFilter(index, {
                      ...filter,
                      value: scalar(e.target.value, field),
                    })
                  }
                >
                  <option value="">{t("editor.choose")}</option>
                  {(field.kind === "choice"
                    ? field.options
                    : ["true", "false"]
                  ).map((v) => (
                    <option key={v} value={v}>
                      {field.kind === "boolean"
                        ? t(v === "true" ? "common.yes" : "common.no")
                        : v}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <label>
                {t("editor.value")}
                <input
                  type={
                    field.kind === "date"
                      ? "date"
                      : field.kind === "datetime"
                        ? "datetime-local"
                        : field.kind === "number"
                          ? "number"
                          : "text"
                  }
                  value={
                    field.kind === "datetime" && filter.value
                      ? dateTimeInput(
                          String(filter.value),
                          state.household.timezone,
                        )
                      : String(filter.value ?? "")
                  }
                  onChange={(e) =>
                    changeFilter(index, {
                      ...filter,
                      value:
                        field.kind === "datetime" && e.target.value
                          ? dateTimeValue(
                              e.target.value,
                              state.household.timezone,
                            )
                          : scalar(e.target.value, field),
                    })
                  }
                />
              </label>
            )}
            <button
              type="button"
              className="button secondary"
              onClick={() => onChange(where.filter((_, i) => i !== index))}
            >
              {t("editor.remove_filter")}
            </button>
          </div>
        );
      })}
      <button
        type="button"
        className="button secondary"
        disabled={where.length >= max || !fields.length}
        onClick={() =>
          onChange([
            ...where,
            { field: fields[0].key, op: "is_empty", value: false },
          ])
        }
      >
        {t("editor.add_filter")}
      </button>
    </fieldset>
  );
}

export function QueryControls({
  query: q,
  type,
  state,
  onChange,
}: {
  query: QuerySpec;
  type: TypeDef;
  state: State;
  onChange: (q: QuerySpec) => void;
}) {
  const fields = type.fields.filter((f) => f.read !== "private" && !f.hidden);
  const dates = fields.filter((f) => ["date", "datetime"].includes(f.kind));
  const numeric = fields.filter((f) => ["money", "number"].includes(f.kind));
  const groups = fields.filter((f) => groupable.includes(f.kind));
  const sortable = fields.filter((f) => f.kind !== "file");
  const update = (change: Partial<QuerySpec>) => onChange({ ...q, ...change });
  return (
    <fieldset className="query-controls">
      <legend>{t("editor.query")}</legend>
      <div className="editor-fields">
        <label>
          {t("editor.period")}
          <select
            value={q.period?.kind ?? ""}
            onChange={(e) =>
              update({
                period: e.target.value
                  ? {
                      kind: e.target.value as NonNullable<
                        QuerySpec["period"]
                      >["kind"],
                      field: q.period?.field ?? dates[0]?.key ?? "",
                    }
                  : null,
                compare:
                  e.target.value && e.target.value !== "all_time"
                    ? q.compare
                    : null,
              })
            }
          >
            <option value="">{t("editor.none")}</option>
            {periods.map((p) => (
              <option key={p} value={p} disabled={!dates.length}>
                {t(`period.${p}`)}
              </option>
            ))}
          </select>
        </label>
        {q.period && (
          <label>
            {t("editor.date_field")}
            <select
              value={q.period.field}
              onChange={(e) =>
                update({ period: { ...q.period!, field: e.target.value } })
              }
            >
              {options(dates)}
            </select>
          </label>
        )}
        <label>
          {t("editor.aggregate")}
          <select
            value={q.aggregate ?? ""}
            onChange={(e) => {
              const aggregate = (e.target.value ||
                null) as QuerySpec["aggregate"];
              update({
                aggregate,
                aggregate_field:
                  aggregate && aggregate !== "count"
                    ? (q.aggregate_field ?? numeric[0]?.key ?? null)
                    : null,
                group_by: aggregate ? q.group_by : null,
                compare: aggregate ? q.compare : null,
              });
            }}
          >
            <option value="">{t("editor.none")}</option>
            {["count", "sum", "avg", "min", "max"].map((a) => (
              <option key={a} value={a}>
                {t(`aggregate.${a}`)}
              </option>
            ))}
          </select>
        </label>
        {q.aggregate && q.aggregate !== "count" && (
          <label>
            {t("editor.value_field")}
            <select
              value={q.aggregate_field ?? ""}
              onChange={(e) => update({ aggregate_field: e.target.value })}
            >
              <option value="">{t("editor.choose")}</option>
              {options(numeric)}
            </select>
          </label>
        )}
        <label>
          {t("editor.group_field")}
          <select
            disabled={!q.aggregate}
            value={q.group_by?.field ?? ""}
            onChange={(e) => {
              const field = fields.find((f) => f.key === e.target.value);
              update({
                group_by: field
                  ? {
                      field: field.key,
                      bucket: dates.includes(field) ? "day" : null,
                      top: 12,
                      others: true,
                    }
                  : null,
              });
            }}
          >
            <option value="">{t("editor.none")}</option>
            {options(groups)}
          </select>
        </label>
        {q.group_by &&
          (dates.some((f) => f.key === q.group_by?.field) ? (
            <label>
              {t("editor.bucket")}
              <select
                value={q.group_by.bucket ?? "day"}
                onChange={(e) =>
                  update({
                    group_by: {
                      ...q.group_by!,
                      bucket: e.target.value as NonNullable<
                        QuerySpec["group_by"]
                      >["bucket"],
                    },
                  })
                }
              >
                {["day", "week", "month", "year"].map((b) => (
                  <option key={b} value={b}>
                    {t(`bucket.${b}`)}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <>
              <label>
                {t("editor.top")}
                <input
                  type="number"
                  min="1"
                  max="31"
                  value={q.group_by.top}
                  onChange={(e) =>
                    update({
                      group_by: { ...q.group_by!, top: Number(e.target.value) },
                    })
                  }
                />
              </label>
              <label className="check-label">
                <input
                  type="checkbox"
                  checked={q.group_by.others}
                  onChange={(e) =>
                    update({
                      group_by: { ...q.group_by!, others: e.target.checked },
                    })
                  }
                />
                {t("editor.others")}
              </label>
            </>
          ))}
        <label className="check-label">
          <input
            type="checkbox"
            checked={Boolean(q.compare)}
            disabled={!q.aggregate || !q.period || q.period.kind === "all_time"}
            onChange={(e) =>
              update({ compare: e.target.checked ? "previous_period" : null })
            }
          />
          {t("editor.compare")}
        </label>
        <label>
          {t("editor.order_by")}
          <select
            value={q.order_by ?? ""}
            onChange={(e) => update({ order_by: e.target.value || null })}
          >
            <option value="">{t("editor.none")}</option>
            {options(sortable)}
          </select>
        </label>
        <label className="check-label">
          <input
            type="checkbox"
            checked={q.descending}
            onChange={(e) => update({ descending: e.target.checked })}
          />
          {t("editor.descending")}
        </label>
        <label>
          {t("editor.limit")}
          <input
            type="number"
            min="1"
            max="200"
            value={q.limit}
            onChange={(e) => update({ limit: Number(e.target.value) })}
          />
        </label>
      </div>
      <FilterRows
        where={q.where}
        fields={fields}
        state={state}
        max={8}
        onChange={(where) => update({ where })}
      />
    </fieldset>
  );
}
