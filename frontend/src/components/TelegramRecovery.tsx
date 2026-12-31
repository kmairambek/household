import { useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { errorText } from "../utils";
export function TelegramRecovery() {
  const [sent, setSent] = useState(false);
  const [username, setUsername] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <details className="recovery">
      <summary>{t("telegram.forgot_password")}</summary>
      <p>{t("telegram.recovery_detail")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {message && <p role="status">{message}</p>}
      <form
        onSubmit={async (event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          setBusy(true);
          setError("");
          try {
            if (!sent) {
              await api("/auth/recover/telegram", { username });
              setSent(true);
              setMessage(t("telegram.recovery_sent"));
            } else {
              await api("/auth/recover/verify", {
                username,
                code: form.get("code"),
                new_password: form.get("new_password"),
              });
              setMessage(t("telegram.recovery_done"));
              setSent(false);
            }
          } catch (error) {
            setError(errorText(error));
          } finally {
            setBusy(false);
          }
        }}
      >
        <label className="field">
          {t("login.username")}
          <input
            required
            autoComplete="username"
            value={username}
            onChange={(event) => {
              setUsername(event.target.value);
              setSent(false);
            }}
            maxLength={150}
          />
        </label>
        {sent && (
          <>
            <label className="field">
              {t("telegram.recovery_code")}
              <input
                name="code"
                required
                inputMode="numeric"
                pattern="[0-9]{8}"
                maxLength={8}
                autoComplete="one-time-code"
              />
            </label>
            <label className="field">
              {t("accountsettings.new_password")}
              <input
                name="new_password"
                type="password"
                required
                minLength={12}
                maxLength={200}
                autoComplete="new-password"
              />
            </label>
          </>
        )}
        <button className="button secondary" disabled={busy}>
          {t(sent ? "telegram.reset_password" : "telegram.send_code")}
        </button>
      </form>
    </details>
  );
}
