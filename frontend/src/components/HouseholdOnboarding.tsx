import { defaultConfig, t } from "../i18n";
import { HomeBasics } from "./HomeBasics";
import { DeletedHouseholds } from "./Lifecycle";
import { useState } from "react";
import { ArrowRight, Home, Leaf, Link, LogOut, Plus } from "lucide-react";
import { api } from "../api";
import { errorText } from "../utils";
import type { Account } from "../types";
export function HouseholdOnboarding({
  account,
  invite,
  onChange,
  onDismissInvite,
  onSignOut,
}: {
  account: Account;
  invite: string;
  onChange: (action: () => Promise<unknown>) => Promise<void>;
  onDismissInvite: () => void;
  onSignOut: () => Promise<void>;
}) {
  const [token, setToken] = useState(invite);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    try {
      await onChange(action);
      onDismissInvite();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <main className="onboarding-page">
      <a className="brand" href="/">
        <span className="brand-symbol">
          <Leaf size={22} />
        </span>
        household.
      </a>
      <section className="panel onboarding-panel">
        <span className="eyebrow">
          {t("householdonboarding.welcome")}{" "}
          {account.user.name || account.user.username}
        </span>
        <h1>
          {invite
            ? t("householdonboarding.a_place_for_you_at_home")
            : t("householdonboarding.start_with_your_household")}
        </h1>
        <p>
          {invite
            ? t(
                "householdonboarding.accept_your_invitation_to_share_this_household_with_its_pe",
              )
            : t(
                "householdonboarding.create_a_shared_space_or_join_the_people_already_waiting_f",
              )}
        </p>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        <DeletedHouseholds account={account} onChange={onChange} />
        {account.households.length > 0 && !invite && (
          <div className="management-list">
            {account.households.map((home) => (
              <button
                className="household-choice"
                key={home.id}
                disabled={busy}
                onClick={() =>
                  void run(() =>
                    api("/households/switch", { household_id: home.id }),
                  )
                }
              >
                <Home size={21} />
                <span>
                  {home.name}
                  <small>
                    {t(`roles.${home.role}`, { defaultValue: home.role })}
                  </small>
                </span>
                <ArrowRight size={18} />
              </button>
            ))}
          </div>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            let value = token.trim();
            try {
              value = new URL(value).searchParams.get("invite") || value;
            } catch {
              /* Raw tokens are accepted too. */
            }
            void run(() => api("/invites/accept", { token: value }));
          }}
        >
          <label className="field">
            {t("householdonboarding.invitation_link_or_code")}
            <input
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
              required
            />
          </label>
          <button className="button primary" disabled={busy}>
            <Link size={16} />
            {busy
              ? t("householdonboarding.one_moment")
              : t("householdonboarding.join_household")}
          </button>
        </form>
        {!invite && (
          <>
            <hr />
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const data = Object.fromEntries(new FormData(e.currentTarget));
                void run(() => api("/households", data));
              }}
            >
              <label className="field">
                {t("householdonboarding.new_household_name")}
                <input
                  name="name"
                  placeholder={t("householdonboarding.our_household")}
                  maxLength={100}
                  required
                />
              </label>
              <HomeBasics config={account.config ?? defaultConfig} />
              <button className="button secondary" disabled={busy}>
                <Plus size={16} />
                {t("householdonboarding.create_household")}
              </button>
            </form>
          </>
        )}
        {invite && (
          <button className="button text" onClick={onDismissInvite}>
            {t("householdonboarding.continue_without_this_invitation")}
          </button>
        )}
        <button
          className="button text"
          onClick={() => void onSignOut().catch((e) => setError(errorText(e)))}
        >
          <LogOut size={16} />
          {t("householdonboarding.sign_out")} {account.user.username}
        </button>
      </section>
    </main>
  );
}
