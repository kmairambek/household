import { useRef, useState } from "react";
import { Download, FileUp, Share2 } from "lucide-react";
import { t } from "../i18n";
import { api, APIError, downloadBlob, newKey } from "../api";
import { errorText } from "../utils";
import { isTelegram } from "../telegram";
import type { State, Receipt } from "../types";

export type Applied = {
  type_keys: string[];
  page_keys: string[];
  changes: Receipt[];
  version: number;
};
type Audience = "household" | "adults" | "private";
export type TemplateContents = {
  collections: {
    name: string;
    read: Audience;
    fields: { label: string; kind: string; options: string[] }[];
  }[];
  pages: {
    name: string;
    read: Audience;
    text: string;
    blocks: {
      title: string;
      kind: string;
      text: string;
      filters: { field: string; values: string[] }[];
    }[];
  }[];
  reminders: { name: string; collection: string }[];
};
type Preview = {
  label: string;
  description: string;
  samples: number;
  contents: TemplateContents;
};
type Saved = {
  filename: string;
  file: Record<string, unknown>;
  contents: TemplateContents;
  added: string[];
  left_out: { where: string; what: string }[];
};
const LARGEST = 200 * 1024;

/** Everything in the file that somebody will read, so nothing in it is a surprise. */
export function Contents({ contents }: { contents: TemplateContents }) {
  const seenBy = (read: Audience) => (
    <small>{t(`template_file.read_${read}`)}</small>
  );
  return (
    <div className="template-contents">
      {contents.collections.map((item, index) => (
        <div key={`c${index}`}>
          <strong>{t("template_file.collection", { name: item.name })}</strong>
          {seenBy(item.read)}
          <p>
            {item.fields
              .map((field) =>
                field.options.length
                  ? `${field.label} (${field.options.join(", ")})`
                  : field.label,
              )
              .join(" · ")}
          </p>
        </div>
      ))}
      {contents.pages.map((item, index) => (
        <div key={`p${index}`}>
          <strong>{t("template_file.page", { name: item.name })}</strong>
          {seenBy(item.read)}
          {item.text && <p>{item.text}</p>}
          <ul>
            {item.blocks.map((block, place) => (
              <li key={place}>
                <span>{block.title}</span>
                <small>{t(`block.${block.kind}`)}</small>
                {block.filters.map((rule, number) => (
                  <small key={number}>
                    {t("template_file.filter", {
                      field: rule.field,
                      values: rule.values.join(", "),
                    })}
                  </small>
                ))}
                {block.text && <p>{block.text}</p>}
              </li>
            ))}
          </ul>
        </div>
      ))}
      {contents.reminders.map((item, index) => (
        <div key={`r${index}`}>
          <strong>{t("template_file.reminder", { name: item.name })}</strong>
          <small>{item.collection}</small>
        </div>
      ))}
    </div>
  );
}

export function ImportTemplate({
  state,
  onApplied,
}: {
  state: State;
  onApplied: (result: Applied) => Promise<void>;
}) {
  const [file, setFile] = useState<Record<string, unknown> | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [name, setName] = useState("");
  const [samples, setSamples] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<{ print: string; request: object } | null>(null);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      // After an unclear answer the same request goes again; after a refusal a new one does.
      if (e instanceof APIError && e.status > 0 && e.status < 500)
        pending.current = null;
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const look = (content: Record<string, unknown>) =>
    run(async () => {
      const found = await api<Preview>("/packs/import", { file: content });
      setFile(content);
      setPreview(found);
    });
  const open = async (chosen?: File) => {
    if (!chosen) return;
    setPreview(null);
    setFile(null);
    setName("");
    setSamples(false);
    let content: unknown;
    try {
      if (chosen.size <= LARGEST) content = JSON.parse(await chosen.text());
    } catch {
      content = undefined;
    }
    if (!content || typeof content !== "object" || Array.isArray(content)) {
      setError(t("errors.template_unreadable"));
      return;
    }
    await look(content as Record<string, unknown>);
  };
  const add = () =>
    run(async () => {
      const print = JSON.stringify([name, samples, preview?.label]);
      if (pending.current?.print !== print)
        pending.current = {
          print,
          request: {
            file,
            name,
            with_samples: samples,
            confirmed: true,
            expected_version: state.household.version,
            idempotency_key: newKey(),
          },
        };
      const result = await api<Applied>(
        "/packs/import",
        pending.current.request,
      );
      pending.current = null;
      setPreview(null);
      setFile(null);
      await onApplied(result);
    });
  return (
    <section className="panel template-file" aria-labelledby="import-title">
      <h2 id="import-title">{t("template_file.import_title")}</h2>
      <p>{t("template_file.import_detail")}</p>
      <label className="button secondary attachment-upload">
        <FileUp size={16} />
        {t("template_file.choose")}
        <input
          type="file"
          accept=".json,application/json"
          disabled={busy}
          onChange={(event) => {
            const chosen = event.target.files?.[0];
            event.target.value = "";
            void open(chosen);
          }}
        />
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {preview && file && (
        <div role="region" aria-label={t("template_file.preview")}>
          <h3>{preview.label}</h3>
          {preview.description && <p>{preview.description}</p>}
          <Contents contents={preview.contents} />
          <label className="field">
            {t("template_file.name")}
            <input
              value={name}
              maxLength={60}
              placeholder={t("template_file.name_example")}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          {preview.samples > 0 && (
            <label className="check-field">
              <input
                type="checkbox"
                checked={samples}
                onChange={(event) => setSamples(event.target.checked)}
              />
              {t("templates.samples")}
            </label>
          )}
          <p className="panel-footnote">{t("template_file.import_safe")}</p>
          <div className="button-row">
            <button
              className="button primary"
              disabled={busy}
              onClick={() => void add()}
            >
              {t("template_file.add")}
            </button>
            <button
              className="button text"
              disabled={busy}
              onClick={() => {
                setPreview(null);
                setFile(null);
              }}
            >
              {t("editor.cancel")}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

export function ExportTemplate({ state }: { state: State }) {
  const [open, setOpen] = useState(false);
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [saved, setSaved] = useState<Saved | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const groups = (
    [
      ["page", "template_file.pages"],
      ["type", "template_file.collections"],
      ["workflow", "template_file.reminders"],
    ] as const
  ).map(([kind, title]) => ({
    kind,
    title,
    items: state.resources
      .filter((item) => item.kind === kind)
      .map((item) => {
        const body = item.body as {
          title?: string;
          plural?: string;
          label?: string;
        };
        return {
          id: `${kind}:${item.key}`,
          name: body.title || body.plural || body.label || item.key,
        };
      }),
  }));
  const keys = (kind: string) =>
    chosen
      .filter((id) => id.startsWith(`${kind}:`))
      .map((id) => id.slice(kind.length + 1));
  const change = (update: () => void) => {
    setSaved(null);
    update();
  };
  const make = async () => {
    setBusy(true);
    setError("");
    try {
      setSaved(
        await api<Saved>("/packs/export", {
          label: label.trim(),
          description: description.trim(),
          type_keys: keys("type"),
          page_keys: keys("page"),
          workflow_keys: keys("workflow"),
        }),
      );
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel template-file" aria-labelledby="export-title">
      <h2 id="export-title">{t("template_file.export_title")}</h2>
      <p>{t("template_file.export_detail")}</p>
      {!open ? (
        <button className="button secondary" onClick={() => setOpen(true)}>
          <Share2 size={16} />
          {t("template_file.start")}
        </button>
      ) : (
        <>
          <label className="field">
            {t("template_file.label")}
            <input
              value={label}
              maxLength={100}
              onChange={(event) => change(() => setLabel(event.target.value))}
            />
          </label>
          <label className="field">
            {t("template_file.description")}
            <input
              value={description}
              maxLength={500}
              onChange={(event) =>
                change(() => setDescription(event.target.value))
              }
            />
          </label>
          {groups
            .filter((group) => group.items.length)
            .map((group) => (
              <fieldset key={group.kind} className="template-choice">
                <legend>{t(group.title)}</legend>
                {group.items.map((item) => (
                  <label className="check-field" key={item.id}>
                    <input
                      type="checkbox"
                      checked={chosen.includes(item.id)}
                      onChange={(event) =>
                        change(() =>
                          setChosen((now) =>
                            event.target.checked
                              ? [...now, item.id]
                              : now.filter((id) => id !== item.id),
                          ),
                        )
                      }
                    />
                    {item.name}
                  </label>
                ))}
              </fieldset>
            ))}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          {!saved && (
            <div className="button-row">
              <button
                className="button primary"
                disabled={busy || !label.trim() || !chosen.length}
                onClick={() => void make()}
              >
                {t("template_file.look")}
              </button>
              <button
                className="button text"
                disabled={busy}
                onClick={() => setOpen(false)}
              >
                {t("editor.cancel")}
              </button>
            </div>
          )}
          {saved && (
            <div role="region" aria-label={t("template_file.in_file")}>
              <h3>{t("template_file.in_file")}</h3>
              <Contents contents={saved.contents} />
              {saved.added.length > 0 && (
                <p>
                  {t("template_file.came_along", {
                    names: saved.added.join(", "),
                  })}
                </p>
              )}
              {saved.left_out.map((item) => (
                <p key={`${item.where}:${item.what}`}>
                  {t("template_file.left_out", item)}
                </p>
              ))}
              <p className="template-care">{t("template_file.read_it")}</p>
              {isTelegram() && <p>{t("template_file.in_browser")}</p>}
              <button
                className="button primary"
                onClick={() =>
                  downloadBlob(
                    new Blob([JSON.stringify(saved.file, null, 2)], {
                      type: "application/json",
                    }),
                    saved.filename,
                  )
                }
              >
                <Download size={16} />
                {t("template_file.save")}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
