import { useEffect, useId, useState } from "react";
import { X } from "lucide-react";
import { api } from "../api";
import { t } from "../i18n";
import { telegram } from "../telegram";
import {
  dateTimeInput,
  dateTimeValue,
  entryText,
  format,
  moneyInput,
  personName,
} from "../utils";
import { filesOf } from "../files";
import type { FieldDef, QueryResult, RecordItem, State } from "../types";
import { FileInput } from "./FileInput";
import { FileThumbs } from "./Files";

/** Sent back by a form when a link its reader cannot see stays as it is. */
const KEEP = "__keep__";
const PAGE = 200;

/** One value on its own, where a link can be opened. Inside a button use `entryText`. */
export function FieldValue({
  field,
  record,
  state,
}: {
  field: FieldDef;
  record: RecordItem;
  state: State;
}) {
  const value = record.body.data[field.key];
  if (field.kind === "file")
    return <FileThumbs files={filesOf(record, field.key)} />;
  if (field.kind === "link" && value)
    return (
      <OpenLink address={String(value)}>
        {entryText(field, record, state)}
      </OpenLink>
    );
  if (Array.isArray(value))
    return (
      <span className="tags">
        {value.map((tag) => (
          <span className="tag" key={tag}>
            {tag}
          </span>
        ))}
      </span>
    );
  return <>{entryText(field, record, state)}</>;
}

function OpenLink({
  address,
  children,
}: {
  address: string;
  children: React.ReactNode;
}) {
  // The server only keeps https addresses. Anything else is shown and never opened.
  if (!address.startsWith("https://")) return <>{children}</>;
  return (
    <a
      className="web-link"
      href={address}
      target="_blank"
      rel="noopener noreferrer"
      onClick={(event) => {
        if (!telegram()) return;
        event.preventDefault();
        telegram()?.openLink(address);
      }}
    >
      {children}
    </a>
  );
}

export function PersonOptions({
  state,
  selected,
}: {
  state: State;
  selected?: string;
}) {
  return (state.members ?? [])
    .filter((person) => person.is_active || person.key === selected)
    .map((person) => (
      <option key={person.key} value={person.key}>
        {personName(state, person.key)}
      </option>
    ));
}

/** The entries of one collection as options, with a way to find others when there are many. */
export function useEntries(typeKey: string, state: State, active = true) {
  const type = state.resources.find(
    (r) => r.kind === "type" && r.key === typeKey,
  );
  const [text, setText] = useState("");
  const [entries, setEntries] = useState<{ key: string; name: string }[]>([]);
  const [many, setMany] = useState(false);
  const [failed, setFailed] = useState(false);
  const title = String(type?.body.title_field ?? "");
  const searchable =
    ((type?.body.fields ?? []) as FieldDef[]).find((f) => f.key === title)
      ?.kind === "text";
  const version = state.household.version;
  useEffect(() => {
    if (!title || !active) return;
    const controller = new AbortController();
    const wait = setTimeout(
      () =>
        api<QueryResult>(
          "/query",
          {
            type_key: typeKey,
            order_by: title,
            limit: PAGE,
            where: text.trim()
              ? [{ field: title, op: "contains", value: text.trim() }]
              : [],
          },
          controller.signal,
        )
          .then((result) => {
            setFailed(false);
            setEntries(
              result.rows.map((row) => ({
                key: row.key,
                name: format(row.body.data[title]),
              })),
            );
            if (!text.trim()) setMany(result.truncated);
          })
          .catch(() => {
            if (!controller.signal.aborted) setFailed(true);
          }),
      text ? 250 : 0,
    );
    return () => {
      clearTimeout(wait);
      controller.abort();
    };
  }, [typeKey, title, text, active, version]);
  return { entries, many: many && searchable, failed, text, setText, type };
}

function EntryInput({
  field,
  record,
  state,
  disabled,
}: {
  field: FieldDef;
  record?: RecordItem;
  state: State;
  disabled: boolean;
}) {
  const saved = String(record?.body.data[field.key] ?? "");
  const unseen = record?.unseen?.includes(field.key);
  const [value, setValue] = useState(unseen ? KEEP : saved);
  const [name, setName] = useState(record?.titles?.[field.key] ?? "");
  const found = useEntries(field.type_key ?? "", state, !disabled);
  const listed = found.entries.some((entry) => entry.key === value);
  return (
    <>
      <select
        name={field.key}
        required={field.required}
        disabled={disabled}
        value={value}
        onChange={(event) => {
          setValue(event.target.value);
          setName(event.target.selectedOptions[0]?.text ?? "");
        }}
      >
        <option value="">{t("data.choose")}</option>
        {unseen && <option value={KEEP}>{t("field.unseen")}</option>}
        {value && value !== KEEP && !listed && (
          <option value={value}>{name}</option>
        )}
        {found.entries.map((entry) => (
          <option key={entry.key} value={entry.key}>
            {entry.name}
          </option>
        ))}
      </select>
      {found.failed && !disabled && <small>{t("field.not_loaded")}</small>}
      {found.many && !disabled && (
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

const same = (a: string, b: string) =>
  a.toLocaleLowerCase() === b.toLocaleLowerCase();

function TagsInput({
  field,
  typeKey,
  saved,
  disabled,
}: {
  field: FieldDef;
  typeKey: string;
  saved: string[];
  disabled: boolean;
}) {
  const [tags, setTags] = useState(saved);
  const [text, setText] = useState("");
  const [known, setKnown] = useState<string[] | null>(null);
  const list = useId();
  const add = (written: string) => {
    const next = [...tags];
    for (const part of written.split(",")) {
      const tag = part.trim().replace(/\s+/g, " ").slice(0, 60);
      if (tag && next.length < 20 && !next.some((other) => same(other, tag)))
        next.push(tag);
    }
    setTags(next);
    setText("");
  };
  return (
    <>
      <input
        list={list}
        value={text}
        disabled={disabled}
        maxLength={200}
        required={field.required && !tags.length}
        placeholder={t("field.tags_help")}
        onFocus={() => {
          if (known || field.read === "private") return;
          setKnown([]);
          api<QueryResult>("/query", {
            type_key: typeKey,
            aggregate: "count",
            group_by: { field: field.key, top: 31, others: false },
            limit: 1,
          })
            .then((result) =>
              setKnown(
                (result.groups ?? []).map((g) => g.label).filter(Boolean),
              ),
            )
            .catch(() => setKnown(null));
        }}
        onChange={(event) => {
          const written = event.target.value;
          // A suggestion is added as soon as it is chosen. The same word being typed may still go on.
          const how = (event.nativeEvent as InputEvent).inputType ?? "";
          const chosen =
            known?.includes(written) && !/^(insertText|delete)/.test(how);
          if (chosen || written.includes(",")) add(written);
          else setText(written);
        }}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          // Someone listing tags is not done with the form yet.
          event.preventDefault();
          add(text);
        }}
        onBlur={() => add(text)}
      />
      <datalist id={list}>
        {known
          ?.filter((tag) => !tags.some((other) => same(other, tag)))
          .map((tag) => (
            <option key={tag} value={tag} />
          ))}
      </datalist>
      <input type="hidden" name={field.key} value={JSON.stringify(tags)} />
      {tags.length > 0 && (
        <span className="tags">
          {tags.map((tag) => (
            <span className="tag" key={tag}>
              {tag}
              {!disabled && (
                <button
                  type="button"
                  aria-label={t("field.remove_tag", { tag })}
                  onClick={() => setTags(tags.filter((other) => other !== tag))}
                >
                  <X size={13} />
                </button>
              )}
            </span>
          ))}
        </span>
      )}
    </>
  );
}

export function FieldInput({
  field: f,
  typeKey,
  record,
  state,
  editable,
  onBusy,
}: {
  field: FieldDef;
  typeKey: string;
  record?: RecordItem;
  state: State;
  editable: boolean;
  /** A form waits with saving while files are on their way. */
  onBusy?: (field: string, busy: boolean) => void;
}) {
  const saved = record?.body.data[f.key];
  if (f.kind === "record")
    return (
      <EntryInput
        field={f}
        record={record}
        state={state}
        disabled={!editable}
      />
    );
  if (f.kind === "file")
    return (
      <FileInput
        field={f}
        saved={filesOf(record, f.key)}
        state={state}
        disabled={!editable}
        onBusy={onBusy}
      />
    );
  if (f.kind === "tags")
    return (
      <TagsInput
        field={f}
        typeKey={typeKey}
        saved={Array.isArray(saved) ? saved : []}
        disabled={!editable}
      />
    );
  if (f.kind === "choice" || f.kind === "member")
    return (
      <select
        name={f.key}
        required={f.required}
        defaultValue={String(saved ?? "")}
        disabled={!editable}
      >
        <option value="">{t("data.choose")}</option>
        {f.kind === "member" ? (
          <PersonOptions state={state} selected={String(saved ?? "")} />
        ) : (
          f.options.map((o) => <option key={o}>{o}</option>)
        )}
      </select>
    );
  if (f.kind === "boolean")
    return (
      <input
        type="checkbox"
        name={f.key}
        defaultChecked={Boolean(saved)}
        disabled={!editable}
      />
    );
  const input = (
    <input
      name={f.key}
      required={f.required}
      disabled={!editable}
      maxLength={f.kind === "link" ? 2000 : 4000}
      type={
        {
          date: "date",
          datetime: "datetime-local",
          number: "number",
          link: "url",
        }[f.kind as string] ?? "text"
      }
      step={f.kind === "number" ? "any" : undefined}
      min={f.min ?? undefined}
      max={f.max ?? undefined}
      pattern={f.kind === "link" ? "https://.+" : undefined}
      title={f.kind === "link" ? t("field.link_help") : undefined}
      inputMode={f.kind === "money" ? "decimal" : undefined}
      placeholder={{ money: "0.00", link: "https://" }[f.kind as string]}
      defaultValue={
        f.kind === "datetime" && saved
          ? dateTimeInput(String(saved), state.household.timezone || "UTC")
          : String(saved ?? "")
      }
    />
  );
  return f.kind === "link" && saved ? (
    <>
      {input}
      <OpenLink address={String(saved)}>{t("field.open")}</OpenLink>
    </>
  ) : (
    input
  );
}

/** What a form holds for one field, as the server expects it. Undefined leaves the saved value alone. */
export function writtenValue(field: FieldDef, form: FormData, state: State) {
  const raw = form.get(field.key);
  if (field.kind === "boolean") return raw === "on";
  if (raw === null || raw === KEEP) return undefined;
  const text = String(raw);
  if (field.kind === "tags" || field.kind === "file") {
    const list = JSON.parse(text) as string[];
    return list.length ? list : null;
  }
  if (text === "") return null;
  if (field.kind === "money") return moneyInput(text);
  if (field.kind === "number") return Number(text);
  if (field.kind === "datetime")
    return dateTimeValue(text, state.household.timezone || "UTC");
  return field.kind === "link" ? text.trim() : text;
}
