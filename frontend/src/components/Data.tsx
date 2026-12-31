import { t as tr } from "../i18n";
import { offlineQuery, rememberQuery } from "../offline";
import { CsvTransfer } from "./CsvTransfer";
import { Agenda } from "./Agenda";
import { CollectionEditor } from "./CollectionEditor";
import { Chart } from "./Chart";
import { useTelegramMainButton } from "../hooks/useTelegramMainButton";
import { useState, useEffect, useRef } from "react";
import type { FormEvent } from "react";
import {
  Home,
  Plus,
  ChevronRight,
  Check,
  Database,
  Settings2,
} from "lucide-react";
import { api, newKey } from "../api";
import type { Filter } from "../queryGrammar";
import {
  errorText,
  format,
  formatValue,
  dateTimeInput,
  dateTimeValue,
  moneyInput,
} from "../utils";
import type {
  Component,
  State,
  TypeDef,
  Resource,
  RecordItem,
  QueryResult,
  FieldDef,
  Mutate,
} from "../types";
import { Icon, Empty } from "./ui";
export function Block({
  component: c,
  where,
  state,
  onEdit,
  onSaved,
  preview = false,
  previewData,
}: {
  component: Component;
  /** This person's own filters. They only narrow what the shared block shows. */
  where?: Filter[];
  state: State;
  onEdit: (type: Resource<TypeDef>, record?: RecordItem) => void;
  onSaved: Mutate;
  preview?: boolean;
  previewData?: QueryResult | null;
}) {
  const [loaded, setData] = useState<QueryResult | null>(null);
  const data = preview ? previewData : loaded;
  const [error, setError] = useState("");
  const saved = state.resources.find(
    (r) => r.kind === "query" && r.key === c.query_key,
  );
  const type = state.resources.find(
    (r) => r.kind === "type" && r.key === (c.type_key ?? saved?.body.type_key),
  ) as Resource<TypeDef> | undefined;
  const typeKey = type?.key;
  const base: Record<string, unknown> = saved?.body ?? {
    type_key: typeKey,
    limit: 100,
    ...(c.kind === "metric" ? { aggregate: "count" } : {}),
  };
  const queryBody = JSON.stringify(
    where?.length
      ? { ...base, where: [...((base.where as Filter[]) ?? []), ...where] }
      : base,
  );
  useEffect(() => {
    if (preview || c.kind === "text" || c.kind === "form" || !typeKey) return;
    let stopped = false;
    setError("");
    (navigator.onLine === false
      ? Promise.resolve(offlineQuery(JSON.parse(queryBody))).then((result) => {
          if (!result)
            throw new Error(
              tr(
                "data.this_collection_is_not_in_your_offline_copy_connect_to_loa",
              ),
            );
          return result;
        })
      : api<QueryResult>("/query", JSON.parse(queryBody)).then((result) => {
          rememberQuery(JSON.parse(queryBody), result, state);
          return result;
        })
    )
      .then((r) => {
        if (!stopped) setData(r);
      })
      .catch((e) => {
        if (!stopped) setError(errorText(e));
      });
    return () => {
      stopped = true;
    };
  }, [state, typeKey, queryBody, c.kind, c.query_key, preview]);
  if (c.kind === "text")
    return (
      <section className={`panel component ${c.span}`}>
        <h3>{c.title}</h3>
        <p className="text-content">{c.text}</p>
      </section>
    );
  if (!type || (c.kind === "form" && state.member.role === "viewer"))
    return null;
  const fields = type.body.fields.filter(
    (f) => !f.hidden && (!c.fields.length || c.fields.includes(f.key)),
  );
  const aggregateField = type.body.fields.find(
    (field) => field.key === saved?.body.aggregate_field,
  );
  return (
    <section className={`panel component ${c.span}`}>
      <div className="block-title">
        <h3>{c.title}</h3>
        {where && where.length > 0 && (
          <span className="pill">{tr("view.filtered")}</span>
        )}
        {c.kind !== "form" &&
          c.kind !== "metric" &&
          c.kind !== "daily_totals" &&
          c.kind !== "chart" &&
          state.member.role !== "viewer" && (
            <button
              className="icon-button"
              aria-label={tr("data.add_value", { value1: type.body.label })}
              onClick={() => onEdit(type)}
            >
              <Plus size={17} />
            </button>
          )}
      </div>
      {error ? (
        <div className="error" role="alert">
          {error}
        </div>
      ) : c.kind === "form" ? (
        <RecordForm
          type={type}
          fields={fields}
          state={state}
          onSave={onSaved}
        />
      ) : !data ? (
        <p className="subtle">{tr("data.loading")}</p>
      ) : c.kind === "metric" ? (
        <div>
          <div className="metric-value">
            {aggregateField
              ? formatValue(aggregateField, data.value, state.household)
              : format(data.value ?? data.total)}
          </div>
          {c.compare && (
            <p className="metric-compare">
              {data.previous_value == null || data.value == null
                ? tr("chart.no_previous")
                : tr("chart.compared", {
                    previous: formatValue(
                      aggregateField,
                      data.previous_value,
                      state.household,
                    ),
                    delta: formatValue(
                      aggregateField,
                      Number(data.value) - Number(data.previous_value),
                      state.household,
                    ),
                  })}
            </p>
          )}
        </div>
      ) : c.kind === "chart" || c.kind === "daily_totals" ? (
        <Chart component={c} data={data} field={aggregateField} state={state} />
      ) : data.rows.length === 0 ? (
        <div className="empty-inline">
          {where?.length ? (
            <p>{tr("view.no_match")}</p>
          ) : (
            <>
              <p>
                {tr("data.empty", {
                  collection: type.body.plural.toLowerCase(),
                })}
              </p>
              <span>{tr("data.add_your_first_one_to_get_started")}</span>
            </>
          )}
        </div>
      ) : c.kind === "agenda" ? (
        <Agenda
          rows={data.rows}
          component={c}
          state={state}
          type={type}
          onEdit={onEdit}
        />
      ) : c.kind === "list" ? (
        <ul className="compact-record-list">
          {data.rows.map((r) => (
            <li key={r.key}>
              <button onClick={() => onEdit(type, r)}>
                <strong>{format(r.body.data[type.body.title_field])}</strong>
                <span>
                  {fields
                    .filter((f) => f.key !== type.body.title_field)
                    .slice(0, 2)
                    .map((f) => (
                      <span key={f.key}>
                        {tr("chart.label_value", {
                          label: f.label,
                          value: formatValue(
                            f,
                            r.body.data[f.key],
                            state.household,
                          ),
                        })}
                      </span>
                    ))}
                </span>
                <ChevronRight size={17} />
              </button>
            </li>
          ))}
        </ul>
      ) : c.kind === "cards" ? (
        <div className="record-cards">
          {data.rows.map((r) => (
            <button key={r.key} onClick={() => onEdit(type, r)}>
              <Icon>
                <Home size={22} />
              </Icon>
              <strong>{format(r.body.data[type.body.title_field])}</strong>
              {fields
                .filter((f) => f.key !== type.body.title_field)
                .slice(0, 3)
                .map((f) => (
                  <span key={f.key}>
                    {f.label}
                    <b>{formatValue(f, r.body.data[f.key], state.household)}</b>
                  </span>
                ))}
            </button>
          ))}
        </div>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                {fields.map((f) => (
                  <th key={f.key}>{f.label}</th>
                ))}
                <th>
                  <span className="sr-only">{tr("data.actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.rows.map((r) => (
                <tr key={r.key}>
                  {fields.map((f) => (
                    <td key={f.key}>
                      {formatValue(f, r.body.data[f.key], state.household)}
                    </td>
                  ))}
                  <td>
                    <button
                      className="icon-button"
                      aria-label={`${state.member.role === "viewer" ? tr("data.view") : tr("data.edit")} ${format(r.body.data[type.body.title_field])}`}
                      onClick={() => onEdit(type, r)}
                    >
                      <ChevronRight size={16} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data?.truncated &&
        c.kind !== "metric" &&
        c.kind !== "daily_totals" &&
        c.kind !== "chart" && (
          <p className="panel-footnote">
            {tr("data.showing_count", {
              shown: data.rows.length,
              count: data.total,
            })}
          </p>
        )}
    </section>
  );
}

export function DataView({
  state,
  types,
  onEdit,
  mutate,
  refresh,
  selectedType,
  onSelectType,
  onNewCollection,
}: {
  state: State;
  types: Resource<TypeDef>[];
  onEdit: (t: Resource<TypeDef>, r?: RecordItem) => void;
  mutate: Mutate;
  refresh: () => Promise<void>;
  selectedType?: string;
  onSelectType?: (key: string) => void;
  onNewCollection?: () => void;
}) {
  const [selected, setSelected] = useState("");
  const [shaping, setShaping] = useState(false);
  const create = onNewCollection && (
    <button className="button secondary" onClick={onNewCollection}>
      <Plus size={16} />
      {tr("collection.new")}
    </button>
  );
  const type =
    types.find((t) => t.key === selectedType) ??
    types.find((t) => t.key === selected) ??
    types[0];
  if (!type)
    return (
      <>
        <Empty
          title={tr("data.what_would_you_like_to_keep_track_of")}
          detail={tr(
            "data.create_a_collection_with_the_assistant_or_a_template",
          )}
        />
        {create}
      </>
    );
  if (shaping && onNewCollection)
    return (
      <CollectionEditor
        key={type.key}
        type={type}
        state={state}
        mutate={mutate}
        onClose={() => setShaping(false)}
        onSaved={() => setShaping(false)}
      />
    );
  return (
    <>
      <div className="collection-tabs">
        {types.map((t) => (
          <button
            key={t.key}
            className={t.key === type.key ? "active" : ""}
            onClick={() => {
              setSelected(t.key);
              onSelectType?.(t.key);
            }}
          >
            <Database size={15} />
            {t.body.plural}
            <small>
              {tr("data.fields_count", {
                count: t.body.fields.filter((f) => !f.hidden).length,
              })}
            </small>
          </button>
        ))}
      </div>
      {onNewCollection && (
        <div className="button-row">
          <button className="button secondary" onClick={() => setShaping(true)}>
            <Settings2 size={16} />
            {tr("collection.edit_named", { name: type.body.plural })}
          </button>
          {create}
        </div>
      )}
      <CsvTransfer
        key={`csv:${type.key}`}
        state={state}
        type={type}
        onChanged={refresh}
      />
      <Block
        key={type.key}
        component={{
          key: type.key,
          kind: "table",
          title: type.body.plural,
          type_key: type.key,
          query_key: null,
          fields: [],
          text: "",
          span: "full",
        }}
        state={state}
        onEdit={onEdit}
        onSaved={mutate}
      />
    </>
  );
}

export function RecordForm({
  type,
  record,
  fields,
  state,
  onSave,
  nativeMainButton = false,
}: {
  type: Resource<TypeDef>;
  record?: RecordItem;
  fields?: FieldDef[];
  state: State;
  onSave: Mutate;
  nativeMainButton?: boolean;
}) {
  const formRef = useRef<HTMLFormElement>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const createKey = useRef("r_" + newKey().replaceAll("-", ""));
  // The fields keep the values this form opened with, even when a newer entry arrives behind it.
  const [opened] = useState(record?.version);
  const editable =
    navigator.onLine !== false &&
    state.member.role !== "viewer" &&
    (type.body.policy.write === "household" ||
      ["owner", "adult"].includes(state.member.role));
  const available = (fields ?? type.body.fields).filter(
    (f) =>
      !f.hidden &&
      (f.read !== "private" || !record || record.owner_id === state.member.id),
  );
  // Only the person who added an entry decides who sees it.
  const ownsEntry = !record || record.owner_id === state.member.id;
  const adult = ["owner", "adult"].includes(state.member.role);
  useTelegramMainButton({
    visible: nativeMainButton && editable,
    priority: 100,
    text: tr(record ? "data.save_changes" : "recordeditor.add"),
    enabled: editable && !busy,
    busy,
    onClick: () => formRef.current?.requestSubmit(),
  });
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    const form = e.currentTarget;
    const values = new FormData(form);
    const data: Record<string, unknown> = {};
    try {
      for (const f of available) {
        const v = values.get(f.key);
        data[f.key] =
          f.kind === "boolean"
            ? v === "on"
            : v === ""
              ? null
              : f.kind === "money"
                ? moneyInput(String(v))
                : f.kind === "number"
                  ? Number(v)
                  : f.kind === "datetime"
                    ? dateTimeValue(
                        String(v),
                        state.household.timezone || "UTC",
                      )
                    : v;
      }
      await onSave(
        [
          {
            op: record ? "records.update" : "records.create",
            key: record?.key ?? createKey.current,
            ...(!record ? { type_key: type.key } : {}),
            ...(ownsEntry
              ? {
                  visibility: String(
                    values.get("entry-visibility") ?? "household",
                  ),
                }
              : {}),
            data,
          },
        ],
        tr(record ? "record.updated" : "record.added", {
          label: type.body.label.toLowerCase(),
        }),
        opened,
      );
      if (!record) {
        form.reset();
        createKey.current = "r_" + newKey().replaceAll("-", "");
      }
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      ref={formRef}
      className="record-form"
      onSubmit={(e) => void submit(e)}
    >
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {available.map((f) => (
        <label
          className={`field ${f.kind === "boolean" ? "checkbox-field" : ""}`}
          key={`${record?.key ?? "new"}:${f.key}`}
        >
          {f.label}
          {f.required && (
            <span className="required" aria-hidden="true">
              {" "}
              *
            </span>
          )}
          {f.kind === "choice" ? (
            <select
              name={f.key}
              required={f.required}
              defaultValue={String(record?.body.data[f.key] ?? "")}
              disabled={!editable}
            >
              <option value="">{tr("data.choose")}</option>
              {f.options.map((o) => (
                <option key={o}>{o}</option>
              ))}
            </select>
          ) : f.kind === "boolean" ? (
            <input
              type="checkbox"
              name={f.key}
              defaultChecked={Boolean(record?.body.data[f.key])}
              disabled={!editable}
            />
          ) : (
            <input
              name={f.key}
              required={f.required}
              disabled={!editable}
              maxLength={4000}
              type={
                f.kind === "date"
                  ? "date"
                  : f.kind === "datetime"
                    ? "datetime-local"
                    : f.kind === "number"
                      ? "number"
                      : "text"
              }
              step={f.kind === "number" ? "any" : undefined}
              inputMode={f.kind === "money" ? "decimal" : undefined}
              placeholder={f.kind === "money" ? "0.00" : undefined}
              defaultValue={
                f.kind === "datetime" && record?.body.data[f.key]
                  ? dateTimeInput(
                      String(record.body.data[f.key]),
                      state.household.timezone || "UTC",
                    )
                  : String(record?.body.data[f.key] ?? "")
              }
            />
          )}
        </label>
      ))}
      {editable && ownsEntry && (
        <label className="field">
          {tr("visibility.label")}
          <select
            name="entry-visibility"
            defaultValue={record?.body.visibility ?? "household"}
          >
            {["household", ...(adult ? ["adults"] : []), "private"].map((v) => (
              <option key={v} value={v}>
                {tr(`visibility.${v}`)}
              </option>
            ))}
          </select>
        </label>
      )}
      {editable && (
        <div className="form-actions">
          <button className="button primary" disabled={busy}>
            {busy
              ? tr("data.saving")
              : record
                ? tr("data.save_changes")
                : tr("data.add_value", {
                    value1: type.body.label.toLowerCase(),
                  })}
            <Check size={15} />
          </button>
          {record && (
            <button
              className="button text danger"
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await onSave(
                    [{ op: "records.archive", key: record.key }],
                    tr("data.archived_value", {
                      value1: type.body.label.toLowerCase(),
                    }),
                    opened,
                  );
                } catch (e) {
                  setError(errorText(e));
                } finally {
                  setBusy(false);
                }
              }}
            >
              {tr("attachments.archive")}
            </button>
          )}
        </div>
      )}
    </form>
  );
}
