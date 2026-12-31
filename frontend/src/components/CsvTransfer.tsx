import { t } from "../i18n";
import { useRef, useState, useEffect } from "react";
import { Download, Upload } from "lucide-react";
import { api, APIError, newKey, downloadBlob } from "../api";
import { errorText } from "../utils";
import type { State, Resource, TypeDef } from "../types";
export function CsvTransfer({
  state,
  type,
  onChanged,
}: {
  state: State;
  type: Resource<TypeDef>;
  onChanged: () => Promise<void>;
}) {
  const [csv, setCsv] = useState("");
  const [filename, setFilename] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const pending = useRef<{ csv: string; key: string; version: number } | null>(
    null,
  );
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return (
    <section className="panel csv-transfer">
      <div className="button-row">
        <button
          className="button secondary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              const result = await api<{
                filename: string;
                csv: string;
                total: number;
              }>("/data/export", { type_key: type.key });
              if (mounted.current)
                downloadBlob(
                  new Blob([result.csv], { type: "text/csv;charset=utf-8" }),
                  result.filename,
                );
            } catch (error) {
              if (mounted.current) setError(errorText(error));
            } finally {
              if (mounted.current) setBusy(false);
            }
          }}
        >
          <Download size={16} />
          {t("csvtransfer.export_csv")}
        </button>
        {state.member.role !== "viewer" && (
          <label className="button secondary attachment-upload">
            <Upload size={16} />
            {t("csvtransfer.choose_csv")}
            <input
              type="file"
              accept=".csv,text/csv"
              disabled={busy}
              onChange={async (e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                setError("");
                setMessage("");
                if (!file) return;
                if (file.size > 512 * 1024) {
                  setError(t("csvtransfer.choose_a_csv_smaller_than_512_kb"));
                  return;
                }
                const text = await file.text();
                if (mounted.current) {
                  setCsv(text);
                  setFilename(file.name);
                  pending.current = null;
                }
              }}
            />
          </label>
        )}
      </div>
      {csv && (
        <div className="csv-preview">
          <strong>{filename}</strong>
          <p>
            {t(
              "csvtransfer.import_creates_new_records_the_whole_file_is_validated_fir",
            )}
          </p>
          <p>
            {t("csvtransfer.column_keys")}
            <code>
              {type.body.fields
                .filter((field) => field.kind !== "file")
                .map((field) => field.key)
                .join(", ")}
            </code>
          </p>
          <pre>{csv.slice(0, 1200)}</pre>
          <button
            className="button primary"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError("");
              if (pending.current?.csv !== csv)
                pending.current = {
                  csv,
                  key: newKey(),
                  version: state.household.version,
                };
              try {
                const result = await api<{ created: number; version: number }>(
                  "/data/import",
                  {
                    type_key: type.key,
                    csv,
                    expected_version: pending.current.version,
                    idempotency_key: pending.current.key,
                  },
                );
                if (!mounted.current) return;
                setMessage(
                  t("csvtransfer.imported_value_records", {
                    value1: result.created,
                  }),
                );
                setCsv("");
                pending.current = null;
                await onChanged();
              } catch (error) {
                if (error instanceof APIError && error.status < 500)
                  pending.current = null;
                if (mounted.current) setError(errorText(error));
              } finally {
                if (mounted.current) setBusy(false);
              }
            }}
          >
            {t("csvtransfer.import_records")}
          </button>
          <button
            className="button text"
            disabled={busy}
            onClick={() => {
              setCsv("");
              pending.current = null;
            }}
          >
            {t("csvtransfer.cancel")}
          </button>
        </div>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {message && (
        <p className="success-note" role="status">
          {message}
        </p>
      )}
    </section>
  );
}
