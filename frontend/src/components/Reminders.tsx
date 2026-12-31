import { useState } from "react";
import { Bell, Check, Plus } from "lucide-react";
import { t } from "../i18n";
import { api } from "../api";
import { errorText, formatDate, relativeDay } from "../utils";
import type { Mutate, Notice, State } from "../types";
import { ReminderRules } from "./ReminderRules";
import { Empty, Icon } from "./ui";

export function Reminders({
  notices,
  state,
  refresh,
  setError,
  navigate,
  mutate,
  notify,
  onAdd,
}: {
  notices: Notice[];
  state: State;
  refresh: () => Promise<void>;
  setError: (error: string) => void;
  navigate: (view: string) => void;
  mutate: Mutate;
  notify: (message: string) => void;
  /** Opens an empty form for a collection. */
  onAdd: (typeKey: string) => void;
}) {
  const [busy, setBusy] = useState(0);
  const when = (value: string) =>
    formatDate(value, state.household, value.length > 10);
  const act = async (notice: Notice, work: () => Promise<void>) => {
    setBusy(notice.id);
    try {
      await work();
    } catch (e) {
      setError(errorText(e));
    } finally {
      // Also after a refusal: someone else may have done it already.
      await refresh().catch(() => undefined);
      setBusy(0);
    }
  };
  const finish = (notice: Notice) =>
    act(notice, async () => {
      const { next } = await api<{ next: string | null }>(
        `/notifications/${notice.id}/done`,
        {},
      );
      notify(
        next
          ? t("reminders.done_next", { date: when(next) })
          : t("reminders.done_last"),
      );
    });
  const read = (notice: Notice) =>
    act(notice, async () => {
      await api(`/notifications/${notice.id}/read`, {});
    });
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
                  {n.label && n.label !== n.title && `${n.label} · `}
                  {when(n.due)} · {relativeDay(n.due, state.household)}
                </p>
              </div>
              {n.action === "done" && (
                <button
                  className="button secondary"
                  aria-label={t("reminders.done_named", { name: n.title })}
                  disabled={busy > 0}
                  onClick={() => void finish(n)}
                >
                  <Check size={15} />
                  {t("reminders.done")}
                </button>
              )}
              {n.action === "add" && n.type_key && (
                <button
                  className="button secondary"
                  aria-label={t("reminders.add_named", { name: n.title })}
                  onClick={() => onAdd(n.type_key!)}
                >
                  <Plus size={15} />
                  {t("reminders.add")}
                </button>
              )}
              {n.read ? (
                <span className="subtle">{t("reminders.read")}</span>
              ) : (
                <button
                  className="button text"
                  disabled={busy > 0}
                  onClick={() => void read(n)}
                >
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
