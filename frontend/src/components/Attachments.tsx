import { useEffect, useRef, useState } from "react";
import { Paperclip, X } from "lucide-react";
import { t } from "../i18n";
import { api, newKey } from "../api";
import { fileSize } from "../files";
import { errorText, formatDate } from "../utils";
import type { FileItem, State } from "../types";
import { FileChooser, useUploads } from "./FileInput";
import { FilePicture, FileViewer } from "./Files";

/** Files beside an entry, for anything its fields have no place for. */
export function Attachments({
  recordKey,
  state,
  onChanged,
}: {
  recordKey: string;
  state: State;
  onChanged: () => Promise<void>;
}) {
  const [items, setItems] = useState<FileItem[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void api<{ items: FileItem[] }>(
      `/records/${recordKey}/attachments`,
      undefined,
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) setItems(result.items);
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(errorText(error));
      });
    return () => controller.abort();
  }, [recordKey, state.household.version]);
  // A repeated request has to be the same request, also when others saved something meanwhile.
  const asked = useRef(new Map<string, number>());
  const save = async (operation: unknown, summary: string, id = newKey()) => {
    const version = asked.current.get(id) ?? state.household.version;
    asked.current.set(id, version);
    await api("/changes", {
      protocol: "household.v1",
      expected_version: version,
      idempotency_key: id,
      summary: summary.slice(0, 240),
      operations: [operation],
    });
    await onChanged();
  };
  const uploads = useUploads(
    ({ id, file }) =>
      save(
        { op: "files.attach", key: file.key, upload_id: id },
        t("file.added", { name: file.filename }),
        `attach_${id}`,
      ),
    recordKey,
  );
  const editable = state.member.role !== "viewer";
  if (!state.files?.enabled && !items.length && !error) return null;
  return (
    <section className="attachments">
      <hr />
      <h3>
        <Paperclip size={17} />
        {t("attachments.attachments")}
      </h3>
      <p>
        {t(
          "attachments.private_files_stay_on_this_server_and_are_excluded_from_ai",
        )}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {items.length > 0 && (
        <ul className="file-list">
          {items.map((item, index) => (
            <li key={item.key}>
              <button
                type="button"
                aria-label={t("file.open", { name: item.filename })}
                onClick={() => setOpen(index)}
              >
                <FilePicture file={item} />
              </button>
              <span className="grow">
                {item.filename}
                <small>
                  {item.missing ? t("file.gone") : fileSize(item.size)} ·{" "}
                  {formatDate(item.created_at, state.household)}
                  {item.scanned === false && ` · ${t("file.not_scanned")}`}
                </small>
              </span>
              {editable && (
                <button
                  type="button"
                  className="icon-button"
                  disabled={busy}
                  aria-label={t("file.remove", { name: item.filename })}
                  title={t("file.remove", { name: item.filename })}
                  onClick={() => {
                    setBusy(true);
                    setError("");
                    void save(
                      { op: "files.archive", key: item.key },
                      t("file.removed", { name: item.filename }),
                    )
                      .catch((e) => setError(errorText(e)))
                      .finally(() => setBusy(false));
                  }}
                >
                  <X size={17} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {editable && state.files?.enabled && (
        <FileChooser
          label={t("attachments.upload_a_file")}
          state={state}
          uploads={uploads}
          room={20 - items.length}
        />
      )}
      {open !== null && items[open] && (
        <FileViewer
          items={items.map((file) => ({ file }))}
          start={open}
          onClose={() => setOpen(null)}
        />
      )}
    </section>
  );
}
