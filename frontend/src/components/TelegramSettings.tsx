import { useEffect, useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { errorText, formatDate } from "../utils";
import { isTelegram, telegram } from "../telegram";
import { SecretReveal } from "./HouseholdSettings";
import type { Account } from "../types";
export function TelegramAccountSettings({
  account,
  reload,
  onSignOut,
}: {
  account: Account;
  reload: () => Promise<void>;
  onSignOut: () => void;
}) {
  const [password, setPassword] = useState("");
  const [link, setLink] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const info = account.telegram;
  if (!account.config?.telegram?.enabled) return null;
  const run = async (action: () => Promise<unknown>, signedOut = false) => {
    setBusy(true);
    setError("");
    try {
      await action();
      setPassword("");
      if (!signedOut) await reload();
    } catch (error) {
      setError(errorText(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel settings-panel">
      <h2>{t("telegram.title")}</h2>
      <p>
        {info?.linked
          ? t("telegram.connected", {
              username: info.username || account.user.name,
            })
          : t("telegram.connect_detail")}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {info?.linked && (
        <>
          <label className="check-field">
            <input
              type="checkbox"
              checked={info.notifications_enabled}
              disabled={busy}
              onChange={(event) =>
                void run(() =>
                  api("/telegram/preferences", {
                    notifications_enabled: event.target.checked,
                  }),
                )
              }
            />
            {t("telegram.personal_reminders")}
          </label>
          {!info.dm_ready && (
            <>
              <p>{t("telegram.start_bot")}</p>
              <a
                className="button secondary"
                href={`https://t.me/${account.config.telegram.bot_username}`}
                target="_blank"
                rel="noreferrer"
                onClick={(event) => {
                  if (isTelegram()) {
                    event.preventDefault();
                    telegram()?.openLink(event.currentTarget.href);
                  }
                }}
              >
                {t("telegram.open_bot")}
              </a>
            </>
          )}
        </>
      )}
      {account.user.has_password !== false ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(
              async () => {
                if (info?.linked) {
                  await api("/telegram/unlink", { current_password: password });
                  setLink("");
                  if (isTelegram()) onSignOut();
                } else {
                  const result = await api<{ url: string; expires_at: string }>(
                    "/telegram/link-token",
                    { current_password: password },
                  );
                  setLink(result.url);
                }
              },
              Boolean(info?.linked && isTelegram()),
            );
          }}
        >
          <label className="field">
            {t("accountsettings.current_password")}
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              maxLength={200}
              required
            />
          </label>
          <button className="button secondary" disabled={busy || !password}>
            {t(info?.linked ? "telegram.disconnect" : "telegram.connect")}
          </button>
        </form>
      ) : (
        <p>{t("telegram.set_password_before_disconnect")}</p>
      )}
      {link && (
        <SecretReveal
          title={t("telegram.connect_link")}
          value={link}
          detail={t("telegram.connect_link_detail")}
        />
      )}
    </section>
  );
}
type Chat = {
  id: string;
  title: string;
  kind: string;
  post_reminders: boolean;
  post_activity: boolean;
  digest_hour: number;
  quiet_start: number;
  quiet_end: number;
};
type Delivery = {
  id: string;
  status: string;
  attempts: number;
  created_at: string;
  response_status?: number | null;
  last_error?: string;
  channel?: string;
};
type TelegramConnectionsData = {
  enabled: boolean;
  chats: Chat[];
  deliveries: Delivery[];
};
export function TelegramConnections() {
  const [data, setData] = useState<TelegramConnectionsData | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const abort = new AbortController();
    void api<TelegramConnectionsData>(
      "/household/telegram",
      undefined,
      abort.signal,
    )
      .then((result) => {
        if (!abort.signal.aborted) setData(result);
      })
      .catch((error) => {
        if (!abort.signal.aborted) setError(errorText(error));
      });
    return () => abort.abort();
  }, []);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await action();
      setData(await api("/household/telegram"));
    } catch (error) {
      setError(errorText(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel settings-panel">
      <h2>{t("telegram.family_groups")}</h2>
      <p>{t("telegram.group_detail")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!data ? (
        <p>{t("data.loading")}</p>
      ) : !data.enabled ? (
        <p>{t("telegram.disabled")}</p>
      ) : (
        <>
          <button
            className="button secondary"
            disabled={busy}
            onClick={() =>
              void run(async () => {
                const result = await api<{ command: string }>(
                  "/household/telegram/bind",
                  {},
                );
                setCode(result.command);
              })
            }
          >
            {t("telegram.generate_bind")}
          </button>
          {code && (
            <SecretReveal
              title={t("telegram.bind_command")}
              value={code}
              detail={t("telegram.bind_detail")}
            />
          )}
          {data.chats.map((chat) => (
            <form
              key={chat.id}
              className="telegram-chat"
              onSubmit={(event) => {
                event.preventDefault();
                const form = new FormData(event.currentTarget);
                void run(() =>
                  api(`/household/telegram/chats/${chat.id}`, {
                    post_reminders: form.has("post_reminders"),
                    post_activity: form.has("post_activity"),
                    digest_hour: Number(form.get("digest_hour")),
                    quiet_start: Number(form.get("quiet_start")),
                    quiet_end: Number(form.get("quiet_end")),
                  }),
                );
              }}
            >
              <h3>{chat.title || t("telegram.family_group")}</h3>
              <label className="check-field">
                <input
                  name="post_reminders"
                  type="checkbox"
                  defaultChecked={chat.post_reminders}
                  disabled={busy}
                />
                {t("telegram.daily_digest")}
              </label>
              <label className="check-field">
                <input
                  name="post_activity"
                  type="checkbox"
                  defaultChecked={chat.post_activity}
                  disabled={busy}
                />
                {t("telegram.activity_posts")}
              </label>
              <div className="form-columns">
                {(["digest_hour", "quiet_start", "quiet_end"] as const).map(
                  (key) => (
                    <label className="field" key={key}>
                      {t(`telegram.${key}`)}
                      <input
                        name={key}
                        type="number"
                        min={0}
                        max={23}
                        required
                        defaultValue={chat[key]}
                        disabled={busy}
                      />
                    </label>
                  ),
                )}
              </div>
              <p>{t("telegram.hours_note")}</p>
              <div className="form-actions">
                <button className="button secondary" disabled={busy}>
                  {t("householdsettings.save_household_settings")}
                </button>
                <button
                  className="button text danger"
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    void run(() =>
                      api(`/household/telegram/chats/${chat.id}/revoke`, {}),
                    )
                  }
                >
                  {t("telegram.unbind")}
                </button>
              </div>
            </form>
          ))}
          <div className="section-heading">
            <h3>{t("telegram.deliveries")}</h3>
            <button
              className="button text"
              disabled={busy}
              onClick={() => void run(async () => {})}
            >
              {t("telegram.refresh")}
            </button>
          </div>
          {!data.deliveries.length && <p>{t("telegram.no_deliveries")}</p>}
          <div className="management-list">
            {data.deliveries.map((delivery) => (
              <div key={delivery.id} className="management-row">
                <div className="grow">
                  <strong>
                    {t(`telegram.status_${delivery.status}`, {
                      defaultValue: delivery.status,
                    })}
                  </strong>
                  <small>
                    {formatDate(delivery.created_at, undefined, true)}
                  </small>
                  {delivery.last_error && <small>{delivery.last_error}</small>}
                </div>
                <span>
                  {t("telegram.attempts", { count: delivery.attempts })}
                </span>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
