import { t } from "../i18n";
import { useRef, useState, useEffect } from "react";
import { Download, Upload } from "lucide-react";
import { api, APIError, newKey, downloadBlob } from "../api";
import { errorText } from "../utils";
import type { FieldDef, State, Resource, TypeDef } from "../types";
/** What each column is called in a file, as the server names it: two fields with one label keep their keys. */
export function columnNames(fields: FieldDef[]) {
  const plain = (text: string) =>
    text.trim().split(/\s+/).join(" ").toLowerCase();
  const labels = fields.map((field) => plain(field.label));
  return fields.map((field, n) =>
    labels.filter((label) => label === labels[n]).length > 1 ||
    fields.some((other) => other !== field && other.key === labels[n])
      ? field.key
      : field.label,
  );
}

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
                if (file.size > 4_000_000) {
                  setError(t("csvtransfer.choose_a_smaller_csv"));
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
              {columnNames(type.body.fields)
                .filter((_, n) => type.body.fields[n].kind !== "file")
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
