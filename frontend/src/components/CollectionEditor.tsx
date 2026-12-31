import { useState } from "react";
import { ArrowDown, ArrowUp, Plus } from "lucide-react";
import { t } from "../i18n";
import { errorText } from "../utils";
import { audienceOf, audiences, makeKey, removalPlan } from "../configuration";
import type { Audience } from "../configuration";
import { fileKinds, kindName } from "../files";
import { IconPicker } from "../icons";
import { ConfirmRemove } from "./ConfirmRemove";
import type { FieldDef, Mutate, Resource, State, TypeDef } from "../types";

const kinds: FieldDef["kind"][] = [
  "text",
  "number",
  "money",
  "date",
  "datetime",
  "boolean",
  "choice",
  "tags",
  "link",
  "member",
  "record",
  "file",
];
/** These say nothing on their own, so they cannot name an entry. */
const nameless: FieldDef["kind"][] = ["tags", "member", "record", "file"];
type Row = Omit<FieldDef, "options"> & { options: string };

export function CollectionEditor({
  type,
  state,
  mutate,
  onClose,
  onSaved,
}: {
  type?: Resource<TypeDef>;
  state: State;
  mutate: Mutate;
  onClose: () => void;
  onSaved: (typeKey: string, pageKey: string | null) => void;
}) {
  const [typeKey] = useState(() => type?.key ?? "");
  const [seen] = useState(type?.version);
  const [label, setLabel] = useState(type?.body.label ?? "");
  const [plural, setPlural] = useState(type?.body.plural ?? "");
  const [rows, setRows] = useState<Row[]>(
    () =>
      type?.body.fields.map((f) => ({
        ...f,
        options: f.options.join("\n"),
      })) ?? [blank(t("collection.first_field"), true)],
  );
  const [title, setTitle] = useState(type?.body.title_field ?? rows[0].key);
  const [audience, setAudience] = useState<Audience>("everyone");
  const [withPage, setWithPage] = useState(true);
  const [icon, setIcon] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const collections = state.resources.filter(
    (r) => r.kind === "type",
  ) as Resource<TypeDef>[];
  const saved = new Set(type?.body.fields.map((f) => f.key));
  const wasRequired = new Set(
    type?.body.fields.filter((f) => f.required).map((f) => f.key),
  );
  const change = (key: string, values: Partial<Row>) =>
    setRows((all) =>
      all.map((row) => (row.key === key ? { ...row, ...values } : row)),
    );
  const move = (from: number, to: number) =>
    setRows((all) => {
      const next = [...all];
      next.splice(to, 0, ...next.splice(from, 1));
      return next;
    });
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    run(async () => {
      const key = typeKey || makeKey(plural, "collection");
      const policy = type?.body.policy ?? {
        ...audiences[audience],
        sealed: false,
      };
      const operations: unknown[] = [
        {
          op: "schema.put_type",
          key,
          definition: {
            label: label.trim(),
            plural: plural.trim(),
            title_field: title,
            policy,
            fields: rows.map((row) => ({
              ...row,
              label: row.label.trim(),
              options:
                row.kind === "choice"
                  ? row.options
                      .split("\n")
                      .map((option) => option.trim())
                      .filter(Boolean)
                  : [],
              type_key: row.kind === "record" ? row.type_key : null,
              min: row.kind === "number" ? (row.min ?? null) : null,
              max: row.kind === "number" ? (row.max ?? null) : null,
              accept: row.kind === "file" ? (row.accept ?? []) : [],
            })),
          },
        },
      ];
      if (!type && withPage)
        operations.push({
          op: "ui.put_page",
          key,
          definition: {
            title: plural.trim(),
            icon,
            policy: {
              ...policy,
              write: policy.read === "private" ? "private" : "adults",
            },
            components: [
              {
                key: "entries",
                // A collection made for pictures opens as pictures.
                kind: rows.some(
                  (row) =>
                    row.kind === "file" &&
                    row.accept?.length &&
                    row.accept.every((kind) =>
                      ["image", "video"].includes(kind),
                    ),
                )
                  ? "gallery"
                  : "table",
                title: plural.trim(),
                type_key: key,
              },
              {
                key: "add",
                kind: "form",
                title: t("data.add_value", {
                  value1: label.trim().toLowerCase(),
                }),
                type_key: key,
              },
            ],
          },
        });
      await mutate(
        operations,
        t(type ? "collection.saved" : "collection.created", {
          name: plural.trim(),
        }),
        seen,
      );
      onSaved(key, !type && withPage ? key : null);
    });
  const removal = type && removalPlan(state, "type", type.key);
  const current = audienceOf(type?.body.policy);
  return (
    <section className="panel collection-editor">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <div className="editor-toolbar">
          <h2>{t(type ? "collection.edit" : "collection.new")}</h2>
          <button
            type="button"
            className="button secondary"
            disabled={busy}
            onClick={onClose}
          >
            {t("editor.cancel")}
          </button>
          <button className="button primary" disabled={busy}>
            {t(type ? "data.save_changes" : "collection.create")}
          </button>
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="editor-fields">
          <label className="field">
            {t("collection.plural")}
            <input
              required
              maxLength={100}
              value={plural}
              placeholder={t("collection.plural_example")}
              onChange={(e) => setPlural(e.target.value)}
            />
          </label>
          <label className="field">
            {t("collection.label")}
            <input
              required
              maxLength={100}
              value={label}
              placeholder={t("collection.label_example")}
              onChange={(e) => setLabel(e.target.value)}
            />
          </label>
          {type ? (
            <p className="field audience-fixed">
              {t("audience.label")}
              <strong>
                {current ? t(`audience.${current}`) : t("audience.custom")}
              </strong>
              <small>{t("audience.fixed")}</small>
            </p>
          ) : (
            <label className="field">
              {t("audience.label")}
              <select
                value={audience}
                onChange={(e) => setAudience(e.target.value as Audience)}
              >
                {Object.keys(audiences).map((name) => (
                  <option key={name} value={name}>
                    {t(`audience.${name}`)}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <h3>{t("collection.fields")}</h3>
        {type && <p className="subtle">{t("collection.fields_help")}</p>}
        <ol className="field-rows">
          {rows.map((row, index) => (
            <li key={row.key} className={row.hidden ? "is-hidden" : ""}>
              <label className="field">
                {t("collection.field_label")}
                <input
                  required
                  maxLength={100}
                  value={row.label}
                  onChange={(e) => change(row.key, { label: e.target.value })}
                />
              </label>
              <label className="field">
                {t("collection.field_kind")}
                <select
                  value={row.kind}
                  disabled={saved.has(row.key)}
                  onChange={(e) =>
                    change(row.key, {
                      kind: e.target.value as FieldDef["kind"],
                    })
                  }
                >
                  {kinds.map((kind) => (
                    <option
                      key={kind}
                      value={kind}
                      disabled={title === row.key && nameless.includes(kind)}
                    >
                      {t(`kind.${kind}`)}
                    </option>
                  ))}
                </select>
              </label>
              {row.kind === "choice" && (
                <label className="field field-options">
                  {t("collection.options")}
                  <textarea
                    required
                    rows={Math.min(10, row.options.split("\n").length + 2)}
                    value={row.options}
                    onChange={(e) =>
                      change(row.key, { options: e.target.value })
                    }
                  />
                </label>
              )}
              {row.kind === "record" && (
                <label className="field field-options">
                  {t("collection.points_to")}
                  <select
                    required
                    value={row.type_key ?? ""}
                    disabled={saved.has(row.key)}
                    onChange={(e) =>
                      change(row.key, { type_key: e.target.value })
                    }
                  >
                    <option value="">{t("data.choose")}</option>
                    {collections.map((other) => (
                      <option key={other.key} value={other.key}>
                        {other.body.plural}
                      </option>
                    ))}
                  </select>
                  <small>{t("collection.points_to_help")}</small>
                </label>
              )}
              {row.kind === "file" && (
                <fieldset className="field-options field-accept">
                  <legend>{t("collection.accept")}</legend>
                  {fileKinds.map((kind) => {
                    const chosen = row.accept?.length ? row.accept : fileKinds;
                    const on = chosen.includes(kind);
                    return (
                      <label className="check-label" key={kind}>
                        <input
                          type="checkbox"
                          checked={on}
                          disabled={on && chosen.length === 1}
                          onChange={() => {
                            const next = fileKinds.filter((other) =>
                              other === kind ? !on : chosen.includes(other),
                            );
                            change(row.key, {
                              // Everything is written as no rule at all.
                              accept:
                                next.length === fileKinds.length ? [] : next,
                            });
                          }}
                        />
                        {kindName(kind)}
                      </label>
                    );
                  })}
                </fieldset>
              )}
              {row.kind === "number" && (
                <div className="field-options field-limits">
                  {(["min", "max"] as const).map((end) => (
                    <label className="field" key={end}>
                      {t(`collection.${end}`)}
                      <input
                        type="number"
                        step="any"
                        value={row[end] ?? ""}
                        placeholder={t("collection.no_limit")}
                        onChange={(e) =>
                          change(row.key, {
                            [end]:
                              e.target.value === ""
                                ? null
                                : Number(e.target.value),
                          })
                        }
                      />
                    </label>
                  ))}
                </div>
              )}
              <div className="field-row-actions">
                <label className="check-label">
                  <input
                    type="checkbox"
                    checked={row.required}
                    disabled={
                      row.hidden || (Boolean(type) && !wasRequired.has(row.key))
                    }
                    onChange={(e) =>
                      change(row.key, { required: e.target.checked })
                    }
                  />
                  {t("collection.required")}
                </label>
                <label className="check-label">
                  <input
                    type="radio"
                    name="title-field"
                    checked={title === row.key}
                    disabled={row.hidden || nameless.includes(row.kind)}
                    onChange={() => setTitle(row.key)}
                  />
                  {t("collection.names_entry")}
                </label>
                {saved.has(row.key) ? (
                  <label className="check-label">
                    <input
                      type="checkbox"
                      checked={Boolean(row.hidden)}
                      disabled={title === row.key}
                      onChange={(e) =>
                        change(row.key, {
                          hidden: e.target.checked,
                          required:
                            !e.target.checked && wasRequired.has(row.key),
                        })
                      }
                    />
                    {t("collection.hide")}
                  </label>
                ) : (
                  <button
                    type="button"
                    className="button text"
                    disabled={title === row.key}
                    onClick={() =>
                      setRows(rows.filter((other) => other.key !== row.key))
                    }
                  >
                    {t("collection.remove_field")}
                  </button>
                )}
                <button
                  type="button"
                  className="icon-button"
                  disabled={!index}
                  aria-label={t("collection.move_up", { field: row.label })}
                  onClick={() => move(index, index - 1)}
                >
                  <ArrowUp size={16} />
                </button>
                <button
                  type="button"
                  className="icon-button"
                  disabled={index === rows.length - 1}
                  aria-label={t("collection.move_down", { field: row.label })}
                  onClick={() => move(index, index + 1)}
                >
                  <ArrowDown size={16} />
                </button>
              </div>
            </li>
          ))}
        </ol>
        <button
          type="button"
          className="button secondary"
          disabled={rows.length >= 32}
          onClick={() => setRows([...rows, blank("", false)])}
        >
          <Plus size={16} />
          {t("collection.add_field")}
        </button>
        {!type && (
          <>
            <label className="check-label collection-page">
              <input
                type="checkbox"
                checked={withPage}
                onChange={(e) => setWithPage(e.target.checked)}
              />
              {t("collection.with_page")}
            </label>
            {withPage && <IconPicker value={icon} onChange={setIcon} />}
          </>
        )}
        {type && removal && (
          <ConfirmRemove
            label={t("collection.remove")}
            detail={t("collection.remove_detail")}
            names={removal.names}
            busy={busy}
            onConfirm={() =>
              void run(async () => {
                await mutate(
                  removal.operations,
                  t("remove.done", { name: type.body.plural }),
                );
                onClose();
              })
            }
          />
        )}
      </form>
    </section>
  );
}

function blank(label: string, required: boolean): Row {
  return {
    key: makeKey("", "field"),
    label,
    kind: "text",
    required,
    options: "",
    read: "household",
    sealed: false,
    hidden: false,
  };
}
