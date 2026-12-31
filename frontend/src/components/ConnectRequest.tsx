import { useCallback, useEffect, useState } from "react";
import { Leaf, Plug, ShieldCheck } from "lucide-react";
import { api } from "../api";
import { applyLocale, defaultConfig, resolveLocale, t } from "../i18n";
import { useTranslation } from "react-i18next";
import type { Account, InstallationConfig } from "../types";
import { errorText } from "../utils";
import { Login } from "./Login";

type Question = {
  client: string;
  goes_to: string;
  on_this_computer: boolean;
  scopes: string[];
  household: string;
  member: string;
  role: string;
  allowed: boolean;
  enabled: boolean;
  problem: string;
};
type Session = {
  authenticated: boolean;
  config?: InstallationConfig;
  needs_household?: boolean;
  preferences?: { locale: string };
};
const FIELDS = [
  "client_id",
  "redirect_uri",
  "response_type",
  "code_challenge",
  "code_challenge_method",
  "scope",
  "state",
  "resource",
];

/** The page an outside assistant sends its person to. Nothing is allowed until they say so here. */
export function ConnectRequest({
  leave = (address: string) => window.location.assign(address),
}: {
  leave?: (address: string) => void;
}) {
  useTranslation();
  const [session, setSession] = useState<Session | null>(null);
  const [account, setAccount] = useState<Account | null>(null);
  const [question, setQuestion] = useState<Question | null>(null);
  const [changes, setChanges] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const asked = useCallback(() => {
    const given = new URLSearchParams(window.location.search);
    return Object.fromEntries(FIELDS.map((key) => [key, given.get(key) ?? ""]));
  }, []);
  const load = useCallback(async () => {
    setError("");
    try {
      const current = await api<Session>("/auth/session");
      setSession(current);
      const config = current.config ?? defaultConfig;
      applyLocale(
        resolveLocale(
          current.preferences?.locale || "",
          "",
          config.locales,
          config.default_locale,
        ),
      );
      if (!current.authenticated) return;
      setAccount(await api<Account>("/account"));
      setQuestion(await api<Question>("/connect/question", asked()));
    } catch (e) {
      setError(errorText(e));
    }
  }, [asked]);
  useEffect(() => {
    void load();
  }, [load]);
  if (session && !session.authenticated)
    return (
      <Login
        registration={false}
        config={session.config ?? defaultConfig}
        invite=""
        onDismissInvite={() => {}}
        onLogin={() => void load()}
      />
    );
  if (!question)
    return (
      <div className="loading">
        <Leaf size={32} />
        <p role={error ? "alert" : undefined}>
          {error || t("app.opening_your_household")}
        </p>
      </div>
    );
  const owner = question.role === "owner";
  const blocked = !question.allowed
    ? t("connect.adults_only")
    : !question.enabled && !owner
      ? t("outside.ask_owner")
      : "";
  const answer = async (allow: boolean) => {
    setBusy(true);
    setError("");
    try {
      const { redirect } = await api<{ redirect: string }>("/connect/answer", {
        ...asked(),
        allow,
        allow_changes: changes && question.scopes.includes("write"),
        enable: allow && owner && !question.enabled,
      });
      leave(redirect);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  };
  return (
    <main className="connect-page">
      <section className="panel settings-panel">
        <div className="settings-title">
          <Plug size={22} />
          <div>
            <h1>{t("connect.title", { client: question.client })}</h1>
            <p>
              {t("connect.as", {
                member: question.member,
                household: question.household,
              })}
            </p>
          </div>
        </div>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {account && account.households.length > 1 && (
          <label className="field">
            {t("connect.household")}
            <select
              value={account.active_household_id ?? ""}
              disabled={busy}
              onChange={(e) => {
                const household_id = e.target.value;
                setBusy(true);
                void api("/households/switch", { household_id })
                  .then(load)
                  .catch((reason) => setError(errorText(reason)))
                  .finally(() => setBusy(false));
              }}
            >
              {account.households.map((home) => (
                <option key={home.id} value={home.id}>
                  {home.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {blocked ? (
          <p className="error" role="alert">
            {blocked}
          </p>
        ) : (
          <>
            <p>{t("connect.can_read")}</p>
            {question.scopes.includes("write") && (
              <label className="field checkbox-field consent-field">
                <input
                  type="checkbox"
                  checked={changes}
                  disabled={busy}
                  onChange={(e) => setChanges(e.target.checked)}
                />
                <span>{t("connect.can_change")}</span>
              </label>
            )}
            {!question.enabled && <p>{t("connect.enables")}</p>}
          </>
        )}
        <div className="connection-note">
          <ShieldCheck size={18} />
          <span>
            {question.on_this_computer
              ? t("connect.goes_here")
              : t("connect.goes_to", { address: question.goes_to })}{" "}
            {t("connect.name_unverified")}
          </span>
        </div>
        <div className="button-row">
          {!blocked && (
            <button
              className="button primary"
              disabled={busy}
              onClick={() => void answer(true)}
            >
              {t("connect.allow")}
            </button>
          )}
          <button
            className="button secondary"
            disabled={busy}
            onClick={() => void answer(false)}
          >
            {t("connect.decline")}
          </button>
        </div>
      </section>
    </main>
  );
}
