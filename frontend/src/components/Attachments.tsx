import { t } from "../i18n";
import { useEffect, useRef, useState } from "react";
import { Download, Paperclip, Upload } from "lucide-react";
import { api, downloadAttachment, newKey, APIError } from "../api";
import { errorText, formatDate } from "../utils";
import type { State } from "../types";
type Attachment = {
  key: string;
  filename: string;
  mime_type: string;
  size: number;
  created_at: string;
};
export function Attachments({
  recordKey,
  state,
  onChanged,
}: {
  recordKey: string;
  state: State;
  onChanged: () => Promise<void>;
}) {
  const [items, setItems] = useState<Attachment[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [maxBytes, setMaxBytes] = useState(5 * 1024 * 1024);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(true);
  const pending = useRef<{ file: File; key: string; version: number } | null>(
    null,
  );
  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    void api<{ enabled: boolean; max_bytes: number; items: Attachment[] }>(
      `/records/${recordKey}/attachments`,
      undefined,
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) {
          setItems(result.items);
          setEnabled(result.enabled);
          setMaxBytes(result.max_bytes);
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(errorText(error));
      });
    return () => {
      mounted.current = false;
      controller.abort();
    };
  }, [recordKey, state.household.version]);
  const upload = async (file: File) => {
    if (file.size > maxBytes) {
      setError(
        t(
          "attachments.the_attachment_is_too_large_choose_a_file_smaller_than_5_m",
        ),
      );
      return;
    }
    setBusy(true);
    setError("");
    if (pending.current?.file !== file)
      pending.current = {
        file,
        key: newKey(),
        version: state.household.version,
      };
    try {
      await api(`/records/${recordKey}/attachments`, file, undefined, {
        "X-File-Name": encodeURIComponent(file.name),
        "X-Expected-Version": String(pending.current.version),
        "X-Idempotency-Key": pending.current.key,
      });
      pending.current = null;
      if (mounted.current) await onChanged();
    } catch (error) {
      if (error instanceof APIError && error.status < 500)
        pending.current = null;
      if (mounted.current) setError(errorText(error));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };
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
      {!enabled ? (
        <p>
          {t("attachments.attachments_are_not_enabled_on_this_installation")}
        </p>
      ) : (
        <>
          {state.member.role !== "viewer" && (
            <label className="button secondary attachment-upload">
              <Upload size={16} />
              {t("attachments.upload_a_file")}
              <input
                type="file"
                accept="application/pdf,image/png,image/jpeg,text/plain,text/csv,.csv"
                disabled={busy}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file) void upload(file);
                }}
              />
            </label>
          )}
          {pending.current && !busy && (
            <button
              className="button text"
              onClick={() => void upload(pending.current!.file)}
            >
              {t("attachments.retry_upload")}
            </button>
          )}
          <small>
            {t(
              "attachments.pdf_png_jpeg_plain_text_or_csv_up_to_5_mb_files_are_scanne",
            )}
          </small>
          <div className="management-list">
            {items.map((item) => (
              <div className="management-row" key={item.key}>
                <div className="grow">
                  <strong>{item.filename}</strong>
                  <small>
                    {new Intl.NumberFormat(
                      document.documentElement.lang,
                    ).format(Math.ceil(item.size / 1024))}{" "}
                    {t("attachments.kb")}{" "}
                    {formatDate(item.created_at, state.household)}
                  </small>
                </div>
                <button
                  className="icon-button"
                  aria-label={t("attachments.download_value", {
                    value1: item.filename,
                  })}
                  onClick={() =>
                    void downloadAttachment(item.key, item.filename).catch(
                      (e) => setError(errorText(e)),
                    )
                  }
                >
                  <Download size={16} />
                </button>
                {state.member.role !== "viewer" && (
                  <button
                    className="button text"
                    disabled={busy}
                    onClick={async () => {
                      setBusy(true);
                      setError("");
                      try {
                        await api(`/attachments/${item.key}/archive`, {
                          expected_version: state.household.version,
                          idempotency_key: newKey(),
                        });
                        if (mounted.current) await onChanged();
                      } catch (error) {
                        if (mounted.current) setError(errorText(error));
                      } finally {
                        if (mounted.current) setBusy(false);
                      }
                    }}
                  >
                    {t("attachments.archive")}
                  </button>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
