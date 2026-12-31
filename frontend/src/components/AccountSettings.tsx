import { t } from "../i18n";
import { Passkeys } from "./Passkeys";
import { AccountLifecycle, DeletedHouseholds } from "./Lifecycle";
import { PasswordSetup } from "./PasswordSetup";
import { TelegramAccountSettings } from "./TelegramSettings";
import { useEffect, useState } from "react";
import { Check, KeyRound, MonitorSmartphone } from "lucide-react";
import { api } from "../api";
import { errorText, formatDate } from "../utils";
import type { Account } from "../types";
type Session = {
  id: string;
  label: string;
  created_at: string;
  last_seen: string;
  current: boolean;
};
function deviceName(label: string) {
  if (!label.startsWith("Mozilla/"))
    return label || t("accountsettings.connected_browser");
  const browser = /Edg\//.test(label)
    ? "Edge"
    : /Firefox\//.test(label)
      ? "Firefox"
      : /Chrome\//.test(label)
        ? "Chrome"
        : /Safari\//.test(label)
          ? "Safari"
          : t("accountsettings.browser");
  const device = /iPhone/.test(label)
    ? "iPhone"
    : /iPad/.test(label)
      ? "iPad"
      : /Android/.test(label)
        ? "Android"
        : /Macintosh/.test(label)
          ? "Mac"
          : /Windows/.test(label)
            ? "Windows"
            : /Linux/.test(label)
              ? "Linux"
              : t("account.this_device");
  return t("account.device", { browser, device });
}
export function AccountSettings({
  account,
  onSignOut,
  reload,
  onChange,
}: {
  account: Account | null;
  onSignOut: () => void;
  reload: () => Promise<void>;
  onChange: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let current = true;
    void api<{ items: Session[] }>("/account/sessions")
      .then((r) => {
        if (current) setSessions(r.items);
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      });
    return () => {
      current = false;
    };
  }, []);
  const run = async (action: () => Promise<void>, success: string) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(success);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="settings-stack">
      {account?.user.has_password === false && (
        <PasswordSetup account={account} reload={reload} />
      )}
      {account && (
        <TelegramAccountSettings
          account={account}
          reload={reload}
          onSignOut={onSignOut}
        />
      )}
      <Passkeys account={account} />
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {message && (
        <div className="success-note" role="status">
          <Check size={16} />
          {message}
        </div>
      )}
      <section className="panel settings-panel">
        <div className="settings-title">
          <MonitorSmartphone size={22} />
          <div>
            <h2>{t("accountsettings.your_account_on_every_device")}</h2>
            <p>
              {account?.user.name} · @{account?.user.username}
            </p>
          </div>
        </div>
        <p>
          {t(
            "accountsettings.use_the_same_server_address_and_your_own_username_and_pass",
          )}
        </p>
        <div className="management-list">
          {sessions.map((session) => (
            <div className="management-row" key={session.id}>
              <MonitorSmartphone size={21} />
              <div className="grow">
                <strong>{deviceName(session.label)}</strong>
                <small>
                  {t("accountsettings.last_seen")}{" "}
                  {formatDate(session.last_seen, undefined, true)}
                </small>
              </div>
              {session.current && (
                <span className="role-badge">
                  {t("accountsettings.this_device")}
                </span>
              )}
              <button
                className="button text"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await api(`/account/sessions/${session.id}/revoke`, {});
                    if (session.current) {
                      onSignOut();
                      return;
                    }
                    setSessions(
                      (await api<{ items: Session[] }>("/account/sessions"))
                        .items,
                    );
                  }, t("accountsettings.device_signed_out"))
                }
              >
                {t("app.sign_out")}
              </button>
            </div>
          ))}
        </div>
      </section>
      {account?.user.has_password !== false && (
        <section className="panel settings-panel">
          <div className="settings-title">
            <KeyRound size={22} />
            <div>
              <h2>{t("accountsettings.change_your_password")}</h2>
              <p>
                {t(
                  "accountsettings.other_devices_will_be_signed_out_this_device_stays_connect",
                )}
              </p>
            </div>
          </div>
          <form
            className="account-form"
            onSubmit={(e) => {
              e.preventDefault();
              const form = e.currentTarget;
              const data = Object.fromEntries(new FormData(form));
              if (data.new_password !== data.confirm_password) {
                setError(t("accountsettings.the_new_passwords_do_not_match"));
                return;
              }
              void run(async () => {
                await api("/account/password", {
                  current_password: data.current_password,
                  new_password: data.new_password,
                });
                form.reset();
                setSessions(
                  (await api<{ items: Session[] }>("/account/sessions")).items,
                );
              }, t("accountsettings.password_changed_other_devices_have_been_signed_out"));
            }}
          >
            <label className="field">
              {t("accountsettings.current_password")}
              <input
                type="password"
                name="current_password"
                autoComplete="current-password"
                required
                maxLength={200}
              />
            </label>
            <label className="field">
              {t("accountsettings.new_password")}
              <input
                type="password"
                name="new_password"
                autoComplete="new-password"
                minLength={12}
                maxLength={200}
                required
              />
            </label>
            <label className="field">
              {t("accountsettings.confirm_new_password")}
              <input
                type="password"
                name="confirm_password"
                autoComplete="new-password"
                minLength={12}
                maxLength={200}
                required
              />
            </label>
            <button className="button primary" disabled={busy}>
              {t("accountsettings.change_password")}
            </button>
          </form>
        </section>
      )}
      {account && (
        <>
          <DeletedHouseholds account={account} onChange={onChange} />
          <AccountLifecycle account={account} onSignOut={onSignOut} />
        </>
      )}
    </div>
  );
}
