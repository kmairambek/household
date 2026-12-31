import { t } from "../i18n";
import type { Mutate, State, Notice } from "../types";
import { Check, Bell } from "lucide-react";
import { Icon, Empty } from "./ui";
import { api } from "../api";
import { errorText, formatDate, relativeDay } from "../utils";
import { ReminderRules } from "./ReminderRules";
export function Reminders({
  notices,
  state,
  refresh,
  setError,
  navigate,
  mutate,
}: {
  notices: Notice[];
  state: State;
  refresh: () => Promise<void>;
  setError: (error: string) => void;
  navigate: (view: string) => void;
  mutate: Mutate;
}) {
  return (
    <>
      <section className="panel">
        {notices.length ? (
          notices.map((n) => (
            <div className="history-item" key={n.id}>
              <Icon>
                <Bell size={18} />
              </Icon>
              <div className="history-copy">
                <button
                  className="record-link"
                  disabled={!n.record_key}
                  onClick={() => navigate(`record:${n.record_key}`)}
                >
                  {n.title}
                </button>
                <p>
                  {formatDate(n.due, state.household)} ·{" "}
                  {relativeDay(n.due, state.household)}
                </p>
              </div>
              {n.read ? (
                <span className="subtle">{t("reminders.read")}</span>
              ) : (
                <button
                  className="button text"
                  onClick={async () => {
                    try {
                      await api(`/notifications/${n.id}/read`, {});
                      await refresh();
                    } catch (e) {
                      setError(errorText(e));
                    }
                  }}
                >
                  <Check size={15} />
                  {t("reminders.mark_read")}
                </button>
              )}
            </div>
          ))
        ) : (
          <Empty
            title={t("reminders.nothing_needs_your_attention")}
            detail={t(
              "reminders.date_reminders_arrive_here_when_a_saved_reminder_rule_beco",
            )}
          />
        )}
      </section>
      {["owner", "adult"].includes(state.member.role) && (
        <ReminderRules state={state} mutate={mutate} />
      )}
    </>
  );
}
