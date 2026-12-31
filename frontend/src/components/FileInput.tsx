import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCcw, Upload, X } from "lucide-react";
import { api, APIError } from "../api";
import { t } from "../i18n";
import {
  acceptOf,
  fileKinds,
  fileSize,
  kindName,
  newUpload,
  uploadFile,
} from "../files";
import type { Uploaded } from "../files";
import { errorText } from "../utils";
import { FilePicture, FileViewer } from "./Files";
import type { FieldDef, FileItem, FileKind, State } from "../types";

type Sending = {
  id: string;
  file: File;
  sent: number;
  /** Known once the server has begun, so that it can be told to forget it. */
  upload?: string;
  error?: string;
  /** Trying the same file again can help. */
  again?: boolean;
};

/** Sends chosen files one after another, and keeps those that failed so they can go on. */
export function useUploads(
  done: (result: Uploaded) => void | Promise<void>,
  recordKey?: string,
) {
  const [items, setItems] = useState<Sending[]>([]);
  const queue = useRef<Sending[]>([]);
  const running = useRef<{ id: string; stop: AbortController } | null>(null);
  const mounted = useRef(true);
  const finished = useRef(done);
  finished.current = done;
  const show = useCallback(() => {
    if (mounted.current) setItems([...queue.current]);
  }, []);
  const change = useCallback(
    (id: string, values: Partial<Sending>) => {
      queue.current = queue.current.map((item) =>
        item.id === id ? { ...item, ...values } : item,
      );
      show();
    },
    [show],
  );
  const run = useCallback(async () => {
    if (running.current) return;
    for (;;) {
      const next = queue.current.find((item) => !item.error);
      if (!next || !mounted.current) break;
      const stop = new AbortController();
      running.current = { id: next.id, stop };
      try {
        const result = await uploadFile(next.file, {
          id: next.id,
          recordKey,
          signal: stop.signal,
          onProgress: (sent, upload) => change(next.id, { sent, upload }),
        });
        if (!mounted.current) return;
        await finished.current(result);
        queue.current = queue.current.filter((item) => item.id !== next.id);
        show();
      } catch (error) {
        if (stop.signal.aborted) continue;
        const refused =
          error instanceof APIError &&
          error.status >= 400 &&
          error.status < 500 &&
          error.code !== "rate_limited";
        change(next.id, {
          error: errorText(error),
          again: !refused || ["file_quota", "upload_gone"].includes(error.code),
        });
      } finally {
        running.current = null;
      }
    }
  }, [change, recordKey, show]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      running.current?.stop.abort();
    };
  }, []);
  const add = (
    files: File[],
    problem: (file: File, index: number) => string | undefined,
  ) => {
    queue.current = [
      ...queue.current,
      ...files.map((file, index) => ({
        id: newUpload(),
        file,
        sent: 0,
        error: problem(file, index),
      })),
    ];
    show();
    void run();
  };
  const retry = (id: string) => {
    change(id, { error: undefined, again: undefined });
    void run();
  };
  const cancel = (id: string) => {
    const item = queue.current.find((other) => other.id === id);
    queue.current = queue.current.filter((other) => other.id !== id);
    if (running.current?.id === id) running.current.stop.abort();
    if (item?.upload)
      // What nobody finishes also goes on its own after a day.
      void api(`/files/uploads/${item.upload}/cancel`, {}).catch(() => {});
    show();
  };
  return { items, add, retry, cancel };
}

function UploadList({ uploads }: { uploads: ReturnType<typeof useUploads> }) {
  if (!uploads.items.length) return null;
  return (
    <ul className="upload-list">
      {uploads.items.map((item) => (
        <li key={item.id}>
          <div className="grow">
            <strong>{item.file.name}</strong>
            {item.error ? (
              <small className="upload-error" role="alert">
                {item.error}
              </small>
            ) : (
              <>
                <small>
                  {item.sent < item.file.size
                    ? t("file.sending", {
                        sent: fileSize(item.sent),
                        size: fileSize(item.file.size),
                      })
                    : t("file.checking")}
                </small>
                <progress
                  aria-label={item.file.name}
                  max={item.file.size}
                  value={item.sent < item.file.size ? item.sent : undefined}
                />
              </>
            )}
          </div>
          {item.error && item.again && (
            <button
              type="button"
              className="icon-button"
              aria-label={t("file.retry", { name: item.file.name })}
              title={t("file.retry", { name: item.file.name })}
              onClick={() => uploads.retry(item.id)}
            >
              <RotateCcw size={17} />
            </button>
          )}
          <button
            type="button"
            className="icon-button"
            aria-label={t("file.cancel", { name: item.file.name })}
            title={t("file.cancel", { name: item.file.name })}
            onClick={() => uploads.cancel(item.id)}
          >
            <X size={17} />
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Chooses files and shows how far they are. */
export function FileChooser({
  label,
  accept,
  state,
  uploads,
  room,
  required,
}: {
  label: string;
  accept?: FileKind[];
  state: State;
  uploads: ReturnType<typeof useUploads>;
  /** How many more files fit. */
  room: number;
  required?: boolean;
}) {
  const max = state.files?.max_bytes ?? 0;
  const left = room - uploads.items.length;
  const kinds = accept?.length ? accept : fileKinds;
  return (
    <>
      <UploadList uploads={uploads} />
      {left > 0 && (
        <span className="button secondary attachment-upload">
          <Upload size={16} />
          {t("file.add")}
          <input
            type="file"
            multiple
            aria-label={label}
            required={required}
            accept={acceptOf(accept)}
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = "";
              uploads.add(files, (file, index) =>
                index >= left
                  ? t("errors.file_limit", { limit: 20 })
                  : file.size > max
                    ? t("errors.file_size", {
                        max_mb: Math.floor(max / 1048576),
                      })
                    : undefined,
              );
            }}
          />
        </span>
      )}
      <small>
        {t("file.takes", {
          kinds: kinds.map(kindName).join(", "),
          size: fileSize(max),
        })}
      </small>
    </>
  );
}

/** The files in one field of a form. They wait on the server until the form is saved. */
export function FileInput({
  field,
  saved,
  state,
  disabled,
  onBusy,
}: {
  field: FieldDef;
  saved: FileItem[];
  state: State;
  disabled: boolean;
  onBusy?: (field: string, busy: boolean) => void;
}) {
  const [files, setFiles] = useState(saved);
  const [open, setOpen] = useState<number | null>(null);
  const uploads = useUploads(({ file }) =>
    setFiles((now) =>
      now.some((other) => other.key === file.key) ? now : [...now, file],
    ),
  );
  const sending = uploads.items.some((item) => !item.error);
  const report = useRef(onBusy);
  report.current = onBusy;
  useEffect(() => {
    report.current?.(field.key, sending);
    return () => report.current?.(field.key, false);
  }, [field.key, sending]);
  return (
    <>
      <input
        type="hidden"
        name={field.key}
        disabled={disabled}
        value={JSON.stringify(files.map((file) => file.key))}
      />
      {files.length > 0 && (
        <ul className="file-list">
          {files.map((file, index) => (
            <li key={file.key}>
              <button
                type="button"
                aria-label={t("file.open", { name: file.filename })}
                onClick={() => setOpen(index)}
              >
                <FilePicture file={file} />
              </button>
              <span className="grow">
                {file.filename}
                <small>
                  {file.missing ? t("file.gone") : fileSize(file.size)}
                  {file.scanned === false && ` · ${t("file.not_scanned")}`}
                </small>
              </span>
              {!disabled && (
                <button
                  type="button"
                  className="icon-button"
                  aria-label={t("file.remove", { name: file.filename })}
                  title={t("file.remove", { name: file.filename })}
                  onClick={() =>
                    setFiles(files.filter((other) => other.key !== file.key))
                  }
                >
                  <X size={17} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {disabled ? (
        !files.length && <span>—</span>
      ) : state.files?.enabled ? (
        <FileChooser
          label={t("file.add_to", { field: field.label })}
          accept={field.accept}
          state={state}
          uploads={uploads}
          room={20 - files.length}
          required={field.required && !files.length && !uploads.items.length}
        />
      ) : (
        <small>{t("file.disabled")}</small>
      )}
      {open !== null && files[open] && (
        <FileViewer
          items={files.map((file) => ({ file }))}
          start={open}
          onClose={() => setOpen(null)}
        />
      )}
    </>
  );
}
