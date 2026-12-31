import { t } from "../i18n";
import { useRef, useState, useEffect } from "react";
import { Search } from "lucide-react";
import { api } from "../api";
import { entryText, errorText, formatValue } from "../utils";
import type { State, RecordItem, Resource, TypeDef } from "../types";
export function SearchView({
  state,
  onEdit,
}: {
  state: State;
  onEdit: (type: Resource<TypeDef>, record: RecordItem) => void;
}) {
  const [text, setText] = useState("");
  const [items, setItems] = useState<
    {
      type_key: string;
      type_label: string;
      matched?: string;
      record: RecordItem;
    }[]
  >([]);
  const [searched, setSearched] = useState(false);
  const [truncated, setTruncated] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  return (
    <section className="panel settings-panel">
      <form
        className="inline-form"
        onSubmit={async (event) => {
          event.preventDefault();
          controller.current?.abort();
          const current = new AbortController();
          controller.current = current;
          setBusy(true);
          setError("");
          try {
            const result = await api<{
              items: typeof items;
              truncated: boolean;
            }>("/search", { text, limit: 30 }, current.signal);
            if (current.signal.aborted) return;
            setItems(result.items);
            setTruncated(result.truncated);
            setSearched(true);
          } catch (error) {
            if (!current.signal.aborted) setError(errorText(error));
          } finally {
            if (!current.signal.aborted) setBusy(false);
          }
        }}
      >
        <label className="field grow">
          {t("search.search_your_household")}
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            minLength={2}
            maxLength={200}
            required
            type="search"
            placeholder={t("search.find_anything_you_track")}
          />
        </label>
        <button className="button primary" disabled={busy}>
          <Search size={16} />
          {t("app.search")}
        </button>
      </form>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="management-list">
        {items.map((item) => {
          const type = state.resources.find(
            (type) => type.kind === "type" && type.key === item.type_key,
          ) as Resource<TypeDef> | undefined;
          const matched =
            item.matched !== type?.body.title_field &&
            type?.body.fields.find((field) => field.key === item.matched);
          return (
            type && (
              <button
                key={item.record.key}
                className="search-result"
                onClick={() => onEdit(type, item.record)}
              >
                <strong>
                  {formatValue(
                    type.body.fields.find(
                      (field) => field.key === type.body.title_field,
                    ),
                    item.record.body.data[type.body.title_field],
                    state.household,
                  )}
                </strong>
                <small>
                  {matched
                    ? `${item.type_label} · ${t("chart.label_value", {
                        label: matched.label,
                        value: entryText(matched, item.record, state),
                      })}`
                    : item.type_label}
                </small>
              </button>
            )
          );
        })}
      </div>
      {searched && !items.length && <p>{t("search.no_matching_records")}</p>}
      {truncated && (
        <p className="panel-footnote">
          {t(
            "search.showing_the_first_results_refine_your_search_to_find_more",
          )}
        </p>
      )}
    </section>
  );
}
