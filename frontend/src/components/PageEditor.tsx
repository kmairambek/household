import { useEffect, useRef, useState } from "react";
import { ArrowUp, ArrowDown } from "lucide-react";
import { t } from "../i18n";
import { api, APIError, newKey } from "../api";
import { errorText } from "../utils";
import {
  editableBlocks,
  normalizeQuery,
  pageOperations,
} from "../queryGrammar";
import type { EditorBlock, QuerySpec } from "../queryGrammar";
import type {
  Component,
  PageDef,
  QueryResult,
  Resource,
  State,
  TypeDef,
} from "../types";
import { audiences, makeKey } from "../configuration";
import type { Audience } from "../configuration";
import { IconPicker, PageIcon } from "../icons";
import { holdsPictures } from "../files";
import { Block } from "./Data";
import { ConfirmRemove } from "./ConfirmRemove";
import { QueryControls } from "./QueryControls";

const kinds: Component["kind"][] = [
  "metric",
  "chart",
  "table",
  "list",
  "cards",
  "gallery",
  "form",
  "agenda",
  "text",
];
export function PageEditor({
  pageKey,
  page,
  state,
  onClose,
  onSaved,
  onAsk,
  onRemove,
}: {
  /** Omit for a new page; its key is made from the title when it is saved. */
  pageKey?: string;
  page?: Resource<PageDef>;
  state: State;
  onClose: () => void;
  onSaved: (pageKey: string) => Promise<void>;
  onAsk: () => void;
  onRemove?: () => Promise<void>;
}) {
  const [title, setTitle] = useState(
    page?.body.title ?? (pageKey ? t("app.overview") : ""),
  );
  const [icon, setIcon] = useState(page?.body.icon ?? null);
  const [audience, setAudience] = useState<Audience>("adults_edit");
  const key = useRef(pageKey);
  const [description, setDescription] = useState(page?.body.description ?? "");
  const [order, setOrder] = useState(page?.body.order ?? 0);
  const [blocks, setBlocks] = useState<EditorBlock[]>(() =>
    editableBlocks(page, state),
  );
  const [selected, setSelected] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<QueryResult | null>(null);
  const [previewError, setPreviewError] = useState("");
  const version = useRef(state.household.version);
  const pending = useRef<{ signature: string; key: string } | null>(null);
  // Other people's changes elsewhere are no reason to start again; a newer version of this page is.
  const queries = page?.body.components.map((c) => c.query_key) ?? [];
  const newer = state.resources.some(
    (r) =>
      ((r.kind === "page" && r.key === pageKey) ||
        (r.kind === "query" && queries.includes(r.key))) &&
      (r.version ?? 0) > version.current,
  );
  const types = state.resources.filter(
    (r) => r.kind === "type",
  ) as Resource<TypeDef>[];
  const current = blocks[selected];
  const component = current?.component;
  const typ = types.find((r) => r.key === current?.query.type_key);
  const queryString = JSON.stringify(current?.query ?? null);
  const needsQuery = Boolean(
    component && !["text", "form"].includes(component.kind),
  );
  useEffect(() => {
    const controller = new AbortController();
    setPreview(null);
    setPreviewError("");
    if (!needsQuery) return () => controller.abort();
    const timer = window.setTimeout(() => {
      void api<QueryResult>(
        "/query",
        JSON.parse(queryString),
        controller.signal,
      )
        .then((data) => {
          if (!controller.signal.aborted) setPreview(data);
        })
        .catch((e) => {
          if (!controller.signal.aborted) setPreviewError(errorText(e));
        });
    }, 350);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [queryString, needsQuery, state.household.version]);
  const change = (next: EditorBlock) => {
    setDirty(true);
    setBlocks((all) => all.map((b, i) => (i === selected ? next : b)));
  };
  const update = (values: Partial<Component>) =>
    change({ ...current, component: { ...current.component, ...values } });
  const updateQuery = (query: QuerySpec) =>
    change({
      component: {
        ...current.component,
        type_key: query.type_key,
        compare: current.component.kind === "metric" && Boolean(query.compare),
      },
      query,
    });
  const move = (from: number, to: number) => {
    if (to < 0 || to >= blocks.length) return;
    const next = [...blocks];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    setBlocks(next);
    setSelected(to);
    setDirty(true);
  };
  const add = () => {
    const type = types[0];
    setBlocks([
      ...blocks,
      {
        component: {
          key: "block_" + newKey().replaceAll("-", "").slice(0, 12),
          kind: type ? "metric" : "text",
          title: t("editor.new_block"),
          type_key: type?.key ?? null,
          query_key: null,
          fields: [],
          text: "",
          span: "full",
        },
        query: normalizeQuery({
          type_key: type?.key,
          aggregate: type ? "count" : null,
        }),
      },
    ]);
    setSelected(blocks.length);
    setDirty(true);
  };
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const rails = blocks.map((b) => b.component.rail).filter(Boolean);
      if (rails.some((rail) => rails.filter((r) => r === rail).length < 2))
        throw new Error(t("editor.rail_min"));
      const savedKey = (key.current ??= makeKey(title, "page"));
      const operations = pageOperations(
        savedKey,
        {
          title,
          description,
          order,
          icon,
          policy: page?.body.policy ?? {
            ...audiences[audience],
            sealed: false,
          },
        },
        blocks,
        state,
      );
      const signature = JSON.stringify(operations);
      if (pending.current?.signature !== signature)
        pending.current = { signature, key: newKey() };
      await api("/changes", {
        protocol: "household.v1",
        expected_version: version.current,
        idempotency_key: pending.current.key,
        summary: t("editor.saved", { title }).slice(0, 240),
        operations,
      });
      await onSaved(savedKey);
      onClose();
    } catch (e) {
      if (e instanceof APIError && e.status < 500) pending.current = null;
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const setKind = (kind: Component["kind"]) => {
    let query = { ...current.query };
    let fields = current.component.fields;
    if (["metric", "chart"].includes(kind)) query.aggregate ||= "count";
    if (["table", "list", "cards", "gallery", "agenda"].includes(kind))
      query = {
        ...query,
        aggregate: null,
        aggregate_field: null,
        group_by: null,
        compare: null,
      };
    if (kind === "list")
      fields = fields.filter((f) => f !== typ?.body.title_field).slice(0, 2);
    if (kind === "agenda")
      fields =
        typ?.body.fields
          .filter((f) => !f.hidden && ["date", "datetime"].includes(f.kind))
          .slice(0, 1)
          .map((f) => f.key) ?? [];
    change({
      component: {
        ...current.component,
        kind,
        fields,
        date_mode: "date",
        chart: kind === "chart" ? { type: "bar", show_values: true } : null,
        compare: kind === "metric" && Boolean(query.compare),
        text: kind === "text" ? current.component.text : "",
        type_key: kind === "text" ? null : query.type_key,
      },
      query,
    });
  };
  const previewState = current
    ? ({
        ...state,
        resources: [
          ...state.resources.filter((r) => r.key !== "editor_preview_query"),
          {
            key: "editor_preview_query",
            kind: "query",
            body: current.query,
            owner_id: state.member.id,
          },
        ],
      } as State)
    : state;
  return (
    <section className="page-editor panel" aria-label={t("editor.title")}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <div className="editor-toolbar">
          <h2>{t("editor.title")}</h2>
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={onClose}
          >
            {t("editor.cancel")}
          </button>
          <button className="button primary" disabled={busy}>
            {t("editor.save")}
          </button>
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {newer && (
          <p className="warning" role="status">
            {t("editor.stale")}
          </p>
        )}
        <div className="editor-fields">
          <label>
            {t("editor.page_title")}
            <input
              required
              maxLength={100}
              value={title}
              onChange={(e) => {
                setTitle(e.target.value);
                setDirty(true);
              }}
            />
          </label>
          <label>
            {t("editor.description")}
            <input
              maxLength={240}
              value={description}
              onChange={(e) => {
                setDescription(e.target.value);
                setDirty(true);
              }}
            />
          </label>
          <label>
            {t("editor.menu_order")}
            <input
              type="number"
              min="0"
              max="100"
              value={order}
              onChange={(e) => {
                setOrder(Number(e.target.value));
                setDirty(true);
              }}
            />
          </label>
          {!page && (
            <label>
              {t("audience.label")}
              <select
                value={audience}
                onChange={(e) => setAudience(e.target.value as Audience)}
              >
                {(["adults_edit", "adults", "me"] as const).map((name) => (
                  <option key={name} value={name}>
                    {t(`audience.${name}`)}
                  </option>
                ))}
              </select>
              <small>{t("audience.page_help")}</small>
            </label>
          )}
        </div>
        <details className="editor-icon">
          <summary>
            <PageIcon name={icon} /> {t("icon.choose")}
          </summary>
          <IconPicker
            value={icon}
            onChange={(name) => {
              setIcon(name);
              setDirty(true);
            }}
          />
        </details>
        <div className="page-editor-layout">
          <aside>
            <ol className="editor-blocks">
              {blocks.map((b, index) => (
                <li
                  key={b.component.key}
                  draggable
                  onDragStart={(e) =>
                    e.dataTransfer.setData("text/plain", String(index))
                  }
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    const from = Number(e.dataTransfer.getData("text/plain"));
                    if (
                      Number.isInteger(from) &&
                      from >= 0 &&
                      from < blocks.length
                    )
                      move(from, index);
                  }}
                >
                  <button
                    type="button"
                    className={
                      selected === index ? "button active" : "button secondary"
                    }
                    onClick={() => setSelected(index)}
                  >
                    {b.component.title}
                  </button>
                  <div>
                    <button
                      type="button"
                      className="button secondary"
                      disabled={!index}
                      onClick={() => move(index, index - 1)}
                      aria-label={t("editor.move_up")}
                    >
                      <ArrowUp size={16} />
                    </button>
                    <button
                      type="button"
                      className="button secondary"
                      disabled={index === blocks.length - 1}
                      onClick={() => move(index, index + 1)}
                      aria-label={t("editor.move_down")}
                    >
                      <ArrowDown size={16} />
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setBlocks(blocks.filter((_, i) => i !== index));
                        setSelected(Math.max(0, selected - 1));
                        setDirty(true);
                      }}
                    >
                      {t("editor.remove_block")}
                    </button>
                  </div>
                </li>
              ))}
            </ol>
            <button
              type="button"
              className="button secondary"
              disabled={blocks.length >= 20}
              onClick={add}
            >
              {t("editor.add_block")}
            </button>
            <button
              type="button"
              className="button secondary"
              disabled={!page || dirty || busy}
              onClick={onAsk}
            >
              {t("editor.ask")}
            </button>
            {dirty && <p className="subtle">{t("editor.save_before_ask")}</p>}
            {page && onRemove && (
              <ConfirmRemove
                label={t("editor.remove_page")}
                detail={t("editor.remove_page_detail")}
                names={[]}
                busy={busy}
                onConfirm={() => {
                  setBusy(true);
                  setError("");
                  void onRemove()
                    .then(onClose)
                    .catch((e) => setError(errorText(e)))
                    .finally(() => setBusy(false));
                }}
              />
            )}
          </aside>
          <div>
            {!current ? (
              <p>{t("editor.empty")}</p>
            ) : (
              <>
                <div className="editor-fields">
                  <label>
                    {t("editor.block_title")}
                    <input
                      required
                      maxLength={100}
                      value={component!.title}
                      onChange={(e) => update({ title: e.target.value })}
                    />
                  </label>
                  <label>
                    {t("editor.kind")}
                    <select
                      value={component!.kind}
                      onChange={(e) =>
                        setKind(e.target.value as Component["kind"])
                      }
                    >
                      {kinds.map((k) => (
                        <option
                          key={k}
                          value={k}
                          disabled={
                            k === "gallery" &&
                            !typ?.body.fields.some(holdsPictures)
                          }
                        >
                          {t(`block.${k}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {t("editor.span")}
                    <select
                      value={component!.span}
                      onChange={(e) =>
                        update({ span: e.target.value as Component["span"] })
                      }
                    >
                      {["full", "half", "third"].map((s) => (
                        <option value={s} key={s}>
                          {t(`span.${s}`)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {t("editor.rail")}
                    <input
                      pattern="[a-z][a-z0-9_]{0,63}"
                      value={component!.rail ?? ""}
                      onChange={(e) => update({ rail: e.target.value || null })}
                    />
                    <small>{t("editor.rail_help")}</small>
                  </label>
                  {component!.kind !== "text" && (
                    <>
                      <label>
                        {t("editor.collection")}
                        <select
                          required
                          value={current.query.type_key}
                          onChange={(e) =>
                            change({
                              component: {
                                ...component!,
                                type_key: e.target.value,
                                fields: [],
                              },
                              query: normalizeQuery({
                                type_key: e.target.value,
                                aggregate: ["metric", "chart"].includes(
                                  component!.kind,
                                )
                                  ? "count"
                                  : null,
                              }),
                            })
                          }
                        >
                          <option value="">{t("editor.choose")}</option>
                          {types.map((r) => (
                            <option key={r.key} value={r.key}>
                              {r.body.plural}
                            </option>
                          ))}
                        </select>
                      </label>
                      {component!.kind !== "form" && (
                        <label>
                          {t("editor.saved_query")}
                          <select
                            value=""
                            onChange={(e) => {
                              const q = state.resources.find(
                                (r) =>
                                  r.kind === "query" &&
                                  r.key === e.target.value,
                              );
                              if (q) updateQuery(normalizeQuery(q.body));
                            }}
                          >
                            <option value="">{t("editor.choose_query")}</option>
                            {state.resources
                              .filter((r) => r.kind === "query")
                              .map((r) => (
                                <option key={r.key} value={r.key}>
                                  {r.key}
                                </option>
                              ))}
                          </select>
                        </label>
                      )}
                    </>
                  )}
                </div>
                {component!.kind === "text" ? (
                  <label>
                    {t("editor.text")}
                    <textarea
                      maxLength={1000}
                      value={component!.text}
                      onChange={(e) => update({ text: e.target.value })}
                    />
                  </label>
                ) : (
                  typ && (
                    <>
                      {!["metric", "chart"].includes(component!.kind) && (
                        <label>
                          {t("editor.fields")}
                          <select
                            multiple
                            value={component!.fields}
                            onChange={(e) =>
                              update({
                                fields: Array.from(
                                  e.target.selectedOptions,
                                  (o) => o.value,
                                ).slice(0, component!.kind === "list" ? 2 : 12),
                              })
                            }
                          >
                            {typ.body.fields
                              .filter(
                                (f) =>
                                  !f.hidden &&
                                  (component!.kind !== "list" ||
                                    f.key !== typ.body.title_field),
                              )
                              .map((f) => (
                                <option key={f.key} value={f.key}>
                                  {f.label}
                                </option>
                              ))}
                          </select>
                        </label>
                      )}
                      {component!.kind === "agenda" && (
                        <label>
                          {t("editor.date_mode")}
                          <select
                            value={component!.date_mode ?? "date"}
                            onChange={(e) =>
                              update({
                                date_mode: e.target
                                  .value as Component["date_mode"],
                              })
                            }
                          >
                            <option value="date">
                              {t("editor.actual_dates")}
                            </option>
                            <option value="yearly">{t("editor.yearly")}</option>
                          </select>
                        </label>
                      )}
                      {component!.kind === "chart" && (
                        <div className="editor-fields">
                          <label>
                            {t("editor.chart_type")}
                            <select
                              value={component!.chart?.type ?? "bar"}
                              onChange={(e) =>
                                change({
                                  query: {
                                    ...current.query,
                                    group_by:
                                      e.target.value === "progress"
                                        ? null
                                        : current.query.group_by,
                                  },
                                  component: {
                                    ...current.component,
                                    chart: {
                                      type: e.target.value as NonNullable<
                                        Component["chart"]
                                      >["type"],
                                      show_values: true,
                                      ...(e.target.value === "progress"
                                        ? { target: 100 }
                                        : {}),
                                    },
                                  },
                                })
                              }
                            >
                              {["bar", "line", "area", "donut", "progress"].map(
                                (k) => (
                                  <option key={k} value={k}>
                                    {t(`mark.${k}`)}
                                  </option>
                                ),
                              )}
                            </select>
                          </label>
                          {component!.chart?.type === "progress" && (
                            <label>
                              {t("editor.target")}
                              <input
                                type="number"
                                required
                                min="0.000001"
                                value={component!.chart.target ?? ""}
                                onChange={(e) =>
                                  update({
                                    chart: {
                                      ...component!.chart!,
                                      target: e.target.value,
                                    },
                                  })
                                }
                              />
                            </label>
                          )}
                          <label className="check-label">
                            <input
                              type="checkbox"
                              checked={component!.chart?.show_values !== false}
                              onChange={(e) =>
                                update({
                                  chart: {
                                    ...component!.chart!,
                                    show_values: e.target.checked,
                                  },
                                })
                              }
                            />
                            {t("editor.show_values")}
                          </label>
                        </div>
                      )}
                      {component!.kind !== "form" && (
                        <QueryControls
                          query={current.query}
                          type={typ.body}
                          state={state}
                          onChange={updateQuery}
                        />
                      )}
                    </>
                  )
                )}
                <h3>{t("editor.preview")}</h3>
                {previewError && (
                  <p className="error" role="status">
                    {previewError}
                  </p>
                )}
                <div inert>
                  {component!.kind === "form" ? (
                    <div className="panel">
                      {typ?.body.fields
                        .filter((f) => !f.hidden)
                        .map((field) => (
                          <label key={field.key}>
                            {field.label}
                            <input disabled />
                          </label>
                        ))}
                    </div>
                  ) : (
                    <Block
                      component={{
                        ...component!,
                        query_key: needsQuery ? "editor_preview_query" : null,
                      }}
                      state={previewState}
                      preview
                      previewData={preview}
                      onEdit={() => {}}
                      onSaved={async () => {}}
                    />
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      </form>
    </section>
  );
}
