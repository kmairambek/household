import { flushQueuedLogout } from "../logout";
import { TelegramRecovery } from "./TelegramRecovery";
import { t } from "../i18n";
import type { InstallationConfig } from "../types";
import { applyLocale, availableLocales, languageName } from "../i18n";
import { loginPasskey, passkeySupported } from "../passkeys";
import i18n from "../i18n";
import { useState } from "react";
import type { FormEvent } from "react";
import { ArrowRight, CircleHelp, Home, Leaf, ShieldCheck } from "lucide-react";
import { api } from "../api";
import { errorText } from "../utils";
import { Icon } from "./ui";
import { HomeBasics } from "./HomeBasics";
/** Where the server says its setup code. */
const LOG = "docker compose logs api";
export function Login({
  config,
  registration,
  firstVisit = false,
  onLogin,
  invite,
  onDismissInvite,
}: {
  registration: boolean;
  /** Nobody has an account on this server yet. */
  firstVisit?: boolean;
  config: InstallationConfig;
  invite: string;
  onDismissInvite: () => void;
  onLogin: () => void;
}) {
  const [chosenLocale, setChosenLocale] = useState<string | null>(null);
  const [register, setRegister] = useState(Boolean(invite) || firstVisit);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    const data = Object.fromEntries(new FormData(e.currentTarget));
    try {
      await flushQueuedLogout();
      await api(
        register ? "/auth/register" : "/auth/login",
        register && invite ? { ...data, invite_token: invite } : data,
      );
      if (!register && invite) await api("/invites/accept", { token: invite });
      if (chosenLocale)
        await api("/account/preferences", { locale: chosenLocale });
      onLogin();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className="login-page">
      <div className="login-art">
        <span className="brand">
          <span className="brand-symbol">
            <Leaf size={23} />
          </span>
          household.
        </span>
        <div>
          <span className="eyebrow">
            {t("login.a_space_for_your_everyday")}
          </span>
          <h1>
            {t("login.less_to_manage")}
            <br />
            {t("login.more_to_come")}
            <br />
            {t("login.home_to")}
          </h1>
          <p>
            {t(
              "login.your_people_your_routines_your_own_little_corner_of_a_busy",
            )}
          </p>
        </div>
        <span className="login-note">
          <ShieldCheck size={18} /> {t("login.self_hosted_private_yours")}
        </span>
      </div>
      <section className="login-form">
        <div className="login-inner">
          <Icon>
            <Home size={25} />
          </Icon>
          <h2>
            {invite
              ? t("login.you_re_invited_home")
              : firstVisit
                ? t("first.title")
                : register
                  ? t("login.make_yourself_at_home")
                  : t("login.welcome_back")}
          </h2>
          <p>
            {invite
              ? register
                ? t("login.create_your_own_account_to_join_this_household")
                : t("login.sign_in_to_accept_your_household_invitation")
              : firstVisit
                ? t("first.detail")
                : register
                  ? t("login.create_your_account_and_a_private_household")
                  : t("login.your_household_is_waiting_on_every_device")}
          </p>
          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}
          <label className="field">
            {t("localepreferences.language")}
            <select
              value={i18n.language}
              onChange={(e) => {
                setChosenLocale(e.target.value);
                applyLocale(e.target.value);
              }}
            >
              {config.locales
                .filter((locale) => availableLocales.includes(locale))
                .map((locale) => (
                  <option key={locale} value={locale}>
                    {languageName(locale)}
                  </option>
                ))}
            </select>
          </label>
          <form id="login-form" onSubmit={(e) => void submit(e)}>
            {firstVisit && (
              <label className="field">
                {t("first.code")}
                <input
                  name="setup_code"
                  required
                  maxLength={40}
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  aria-describedby="setup-code-help"
                />
                <small id="setup-code-help">
                  {t("first.code_help")} <code>{LOG}</code>
                </small>
              </label>
            )}
            {register && (
              <>
                <label className="field">
                  {t("login.your_name")}
                  <input
                    name="name"
                    required
                    maxLength={80}
                    autoComplete="given-name"
                  />
                </label>
                {!invite && (
                  <label className="field">
                    {t("householdsettings.household_name")}
                    <input
                      name="household_name"
                      required
                      maxLength={100}
                      placeholder={t("householdonboarding.our_household")}
                    />
                  </label>
                )}
              </>
            )}
            <label className="field">
              {t("login.username")}
              <input
                name="username"
                autoComplete="username"
                required
                maxLength={150}
              />
            </label>
            <label className="field">
              {t("login.password")}
              <input
                name="password"
                type="password"
                autoComplete={register ? "new-password" : "current-password"}
                required
                minLength={register ? 12 : 1}
                maxLength={200}
              />
            </label>
            {register && !invite && <HomeBasics config={config} />}
            <button className="button primary full-width" disabled={busy}>
              {busy
                ? t("householdonboarding.one_moment")
                : register
                  ? invite
                    ? t("login.create_account_join")
                    : t("login.create_account_household")
                  : invite
                    ? t("login.sign_in_join")
                    : t("login.come_on_in")}
              <ArrowRight size={17} />
            </button>
          </form>
          {!register &&
            config.passkeys_enabled &&
            passkeySupported() &&
            (!config.passkey_origins?.length ||
              config.passkey_origins.includes(window.location.origin)) && (
              <button
                className="button secondary full-width"
                disabled={busy}
                onClick={async () => {
                  const form = document.getElementById(
                    "login-form",
                  ) as HTMLFormElement;
                  const username = String(
                    new FormData(form).get("username") || "",
                  );
                  if (!username) {
                    setError(t("login.enter_your_username_to_use_a_passkey"));
                    return;
                  }
                  setBusy(true);
                  setError("");
                  try {
                    await flushQueuedLogout();
                    await loginPasskey(username);
                    if (invite) await api("/invites/accept", { token: invite });
                    if (chosenLocale)
                      await api("/account/preferences", {
                        locale: chosenLocale,
                      });
                    onLogin();
                  } catch (error) {
                    setError(errorText(error));
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t("login.sign_in_with_a_passkey")}
              </button>
            )}
          {(registration || invite) && (
            <button
              className="button text full-width"
              onClick={() => setRegister(!register)}
            >
              {register
                ? t("login.already_have_an_account_sign_in")
                : invite
                  ? t("login.create_an_account_to_join")
                  : t("login.new_here_create_your_household")}
            </button>
          )}
          {invite && (
            <button
              className="button text full-width"
              onClick={() => {
                setRegister(false);
                setError("");
                onDismissInvite();
              }}
            >
              {t("householdonboarding.continue_without_this_invitation")}
            </button>
          )}
          <p className="login-help">
            <CircleHelp size={15} />{" "}
            {registration || firstVisit
              ? t("login.your_data_stays_on_this_installation")
              : t(
                  "login.your_installation_operator_can_create_an_account_for_you",
                )}
          </p>
          {!register && config.telegram?.enabled && <TelegramRecovery />}
        </div>
      </section>
    </main>
  );
}
