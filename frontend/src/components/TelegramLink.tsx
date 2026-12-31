import { useState } from "react";
import { t } from "../i18n";
import { api } from "../api";
import { errorText } from "../utils";
import { saveTelegramSession } from "../telegramAuth";
import type { TelegramSession } from "../telegramAuth";
export function TelegramLink({
  session,
  registration,
  invite,
  onLinked,
  launchError = "",
}: {
  session: TelegramSession | null;
  registration: boolean;
  invite: string;
  onLinked: () => void;
  launchError?: string;
}) {
  const [mode, setMode] = useState<"link" | "join" | "register">(
    invite ? "join" : "link",
  );
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!session?.ticket)
    return (
      <main className="onboarding-page">
        <section className="panel onboarding-panel">
          <h1>{t("telegram.open_from_bot")}</h1>
          <p>{launchError || t("telegram.launch_help")}</p>
          <a className="button secondary" href="/">
            {t("telegram.open_web")}
          </a>
        </section>
      </main>
    );
  return (
    <main className="onboarding-page telegram-link">
      <section className="panel onboarding-panel">
        <h1>
          {t("telegram.welcome", { name: session.telegram?.first_name || "" })}
        </h1>
        <p>{t("telegram.link_detail")}</p>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div
          className="collection-tabs"
          role="group"
          aria-label={t("telegram.account_choice")}
        >
          <button
            className={mode === "link" ? "active" : ""}
            onClick={() => setMode("link")}
          >
            {t("telegram.existing_account")}
          </button>
          {invite && (
            <button
              className={mode === "join" ? "active" : ""}
              onClick={() => setMode("join")}
            >
              {t("telegram.join_invite")}
            </button>
          )}
          {registration && (
            <button
              className={mode === "register" ? "active" : ""}
              onClick={() => setMode("register")}
            >
              {t("telegram.new_household")}
            </button>
          )}
        </div>
        <form
          key={mode}
          onSubmit={async (event) => {
            event.preventDefault();
            setBusy(true);
            setError("");
            const data = Object.fromEntries(new FormData(event.currentTarget));
            try {
              const result = await api<TelegramSession>(`/telegram/${mode}`, {
                ...data,
                ticket: session.ticket,
                ...(mode === "join" ? { invite_token: invite } : {}),
              });
              await saveTelegramSession(result);
              if (mode === "link" && invite)
                await api("/invites/accept", { token: invite });
              onLinked();
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          {mode === "link" ? (
            <label className="field">
              {t("login.username")}
              <input
                name="username"
                required
                autoComplete="username"
                maxLength={150}
              />
            </label>
          ) : (
            <label className="field">
              {t("login.your_name")}
              <input
                name="name"
                required
                defaultValue={session.telegram?.first_name}
                autoComplete="given-name"
                maxLength={80}
              />
            </label>
          )}
          {mode === "register" && (
            <label className="field">
              {t("householdsettings.household_name")}
              <input name="household_name" required maxLength={100} />
            </label>
          )}
          {mode !== "join" && (
            <label className="field">
              {t("login.password")}
              <input
                name="password"
                type="password"
                required
                minLength={mode === "register" ? 12 : 1}
                maxLength={200}
                autoComplete={
                  mode === "register" ? "new-password" : "current-password"
                }
              />
            </label>
          )}
          <button className="button primary" disabled={busy}>
            {busy
              ? t("householdonboarding.one_moment")
              : mode === "link"
                ? t("telegram.link_account")
                : mode === "join"
                  ? t("householdonboarding.join_household")
                  : t("householdonboarding.create_household")}
          </button>
        </form>
        {mode === "join" && (
          <p className="panel-footnote">{t("telegram.password_later")}</p>
        )}
      </section>
    </main>
  );
}
