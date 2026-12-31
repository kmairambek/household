import { t } from "../i18n";
import { Attachments } from "./Attachments";
import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { RecordForm } from "./Data";
import type { Mutate, State, Resource, TypeDef, RecordItem } from "../types";
export type Editing = { type: Resource<TypeDef>; record?: RecordItem };
export function RecordEditor({
  editing,
  setEditing,
  types,
  state,
  mutate,
  refresh,
}: {
  editing: Editing;
  setEditing: (editing: Editing | null) => void;
  types: Resource<TypeDef>[];
  state: State;
  mutate: Mutate;
  refresh: () => Promise<void>;
}) {
  const close = useRef(setEditing);
  close.current = setEditing;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    const focusable = () =>
      Array.from(
        dialog?.querySelectorAll<HTMLElement>(
          "button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)",
        ) ?? [],
      );
    focusable()[0]?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close.current(null);
      }
      if (event.key !== "Tab") return;
      const items = focusable();
      if (event.shiftKey && document.activeElement === items[0]) {
        event.preventDefault();
        items.at(-1)?.focus();
      }
      if (!event.shiftKey && document.activeElement === items.at(-1)) {
        event.preventDefault();
        items[0]?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [editing.record?.key, editing.type.key]);
  return (
    <div className="modal-backdrop" onClick={() => setEditing(null)}>
      <section
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="editor-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-heading">
          <h2 id="editor-title">
            {editing.record
              ? state.member.role === "viewer"
                ? t("data.view")
                : t("data.edit")
              : t("recordeditor.add")}{" "}
            {editing.type.body.label.toLowerCase()}
          </h2>
          <button
            className="icon-button"
            aria-label={t("recordeditor.close_editor")}
            onClick={() => setEditing(null)}
          >
            <X size={20} />
          </button>
        </div>
        {!editing.record && (
          <label className="field">
            {t("recordeditor.collection")}
            <select
              value={editing.type.key}
              onChange={(e) =>
                setEditing({
                  type: types.find((t) => t.key === e.target.value)!,
                })
              }
            >
              {types.map((t) => (
                <option key={t.key} value={t.key}>
                  {t.body.plural}
                </option>
              ))}
            </select>
          </label>
        )}
        <RecordForm
          nativeMainButton
          key={`${editing.type.key}:${editing.record?.key || "new"}`}
          type={editing.type}
          record={editing.record}
          state={state}
          onSave={async (ops, summary, seen) => {
            await mutate(ops, summary, seen);
            close.current(null);
          }}
        />
        {editing.record && (
          <Attachments
            key={editing.record.key}
            recordKey={editing.record.key}
            state={state}
            onChanged={refresh}
          />
        )}
      </section>
    </div>
  );
}
