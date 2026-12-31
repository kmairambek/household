import { t } from "../i18n";
import type { State, Receipt } from "../types";
import { Check, RotateCcw } from "lucide-react";
import { Icon, Empty } from "./ui";
import { formatDate } from "../utils";
export function Activity({
  history,
  state,
  busy,
  revert,
}: {
  history: Receipt[];
  state: State;
  busy: boolean;
  revert: (item: Receipt) => Promise<void>;
}) {
  return (
    <section className="panel history-panel">
      {history.length ? (
        history.map((item) => (
          <div className="history-item" key={item.id}>
            <Icon>
              {item.source === "undo" ? (
                <RotateCcw size={18} />
              ) : (
                <Check size={18} />
              )}
            </Icon>
            <div className="history-copy">
              <strong>{item.summary}</strong>
              <p>
                {formatDate(item.created_at, state.household, true)}{" "}
                <span>·</span>{" "}
                {t("activity.changes_count", { count: item.operation_count })}{" "}
                <span>·</span>{" "}
                {t(`source.${item.source}`, { defaultValue: item.source })}
              </p>
            </div>
            <span className="version">
              {t("activity.v")} {item.version}
            </span>
            <button
              className="button text"
              disabled={
                busy ||
                !(item.can_undo ?? item.version === state.household.version)
              }
              onClick={() => void revert(item)}
            >
              <RotateCcw size={15} />
              {item.source === "undo"
                ? t("activity.restore")
                : t("activity.undo")}
            </button>
          </div>
        ))
      ) : (
        <Empty
          title={t("activity.a_fresh_start")}
          detail={t(
            "activity.your_changes_will_appear_here_with_a_clear_path_to_undo_th",
          )}
        />
      )}
      <p className="panel-footnote">
        {t(
          "activity.only_your_own_changes_are_listed_undo_is_available_for_the",
        )}
      </p>
    </section>
  );
}
