import { useEffect, useState } from "react";
import { RotateCcw } from "lucide-react";
import { t } from "../i18n";
import { api } from "../api";
import { errorText, formatDate } from "../utils";
import { restoreOperations } from "../configuration";
import type { RemovedItem } from "../configuration";
import { FileSpace } from "./FileSpace";
import { Empty } from "./ui";
import type { Mutate, State } from "../types";

export function RemovedItems({
  state,
  mutate,
}: {
  state: State;
  mutate: Mutate;
}) {
  const [result, setResult] = useState<{
    items: RemovedItem[];
    truncated: boolean;
  } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void api<{ items: RemovedItem[]; truncated: boolean }>(
      "/archive",
      undefined,
      controller.signal,
    )
      .then((next) => {
        if (!controller.signal.aborted) setResult(next);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [state.household.id, state.household.version]);
  const restore = async (item: RemovedItem) => {
    setBusy(true);
    setError("");
    try {
      await mutate(
        restoreOperations(item),
        t("removed.done", { name: item.label }).slice(0, 240),
      );
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <section className="panel settings-panel">
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {!result ? (
          !error && <p className="subtle">{t("data.loading")}</p>
        ) : result.items.length === 0 ? (
          <Empty
            title={t("removed.empty")}
            detail={t("removed.empty_detail")}
          />
        ) : (
          <div className="management-list">
            {result.items.map((item) => {
              const also = item.needs
                .filter((need) => need.kind !== "query")
                .map((need) => need.label);
              return (
                <div
                  className="management-row"
                  key={`${item.kind}:${item.key}`}
                >
                  <div className="grow">
                    <strong>{item.label}</strong>
                    <small>
                      {item.in || t(`removed.kind_${item.kind}`)} ·{" "}
                      {formatDate(item.removed_at, state.household, true)}
                      {also.length > 0 &&
                        ` · ${t("removed.also", { names: also.join(", ") })}`}
                    </small>
                  </div>
                  <button
                    className="button secondary"
                    disabled={busy}
                    aria-label={t("removed.restore_named", {
                      name: item.label,
                    })}
                    onClick={() => void restore(item)}
                  >
                    <RotateCcw size={15} />
                    {t("activity.restore")}
                  </button>
                </div>
              );
            })}
          </div>
        )}
        {result?.truncated && (
          <p className="panel-footnote">{t("removed.truncated")}</p>
        )}
      </section>
      <FileSpace state={state} />
    </>
  );
}
