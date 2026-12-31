import { t } from "../i18n";
import { HouseholdLifecycle } from "./Lifecycle";
import { telegramLink } from "../telegram";
import { availableLocales, languageName, defaultConfig } from "../i18n";
import { useEffect, useState } from "react";
import { Check, Copy, Home, Link, Plus, Users } from "lucide-react";
import { api } from "../api";
import { errorText, formatDate } from "../utils";
import type { Account, HouseholdSettings, State } from "../types";

type Member = {
  id: number;
  name: string;
  username: string;
  role: string;
  is_active: boolean;
};
type Invite = {
  id: string;
  role: string;
  expires_at: string;
  revoked_at?: string | null;
  accepted_at?: string | null;
};
const roles = ["adult", "member", "viewer"];

export function SecretReveal({
  title,
  value,
  detail,
}: {
  title: string;
  value: string;
  detail: string;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="secret-reveal" role="status">
      <strong>{title}</strong>
      <p>{detail}</p>
      <div className="copy-field">
        <input
          aria-label={title}
          readOnly
          value={value}
          onFocus={(e) => e.target.select()}
        />
        <button
          className="button secondary"
          onClick={async (event) => {
            const input =
              event.currentTarget.parentElement?.querySelector("input");
            try {
              if (!navigator.clipboard)
                throw new Error("clipboard unavailable");
              await navigator.clipboard.writeText(value);
              setCopied(true);
            } catch {
              input?.focus();
              input?.select();
              setCopied(false);
            }
          }}
        >
          {copied ? <Check size={16} /> : <Copy size={16} />}{" "}
          {copied ? t("householdsettings.copied") : t("householdsettings.copy")}
        </button>
      </div>
    </div>
  );
}

export function HouseholdSettingsView({
  state,
  account,
  onReload,
  onHouseholdChange,
}: {
  state: State;
  account: Account | null;
  onReload: () => Promise<void>;
  onHouseholdChange: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [locale, setLocale] = useState(state.household.locale || "en");
  const [timezone, setTimezone] = useState(state.household.timezone || "UTC");
  const [currency, setCurrency] = useState(state.household.currency || "USD");
  const [name, setName] = useState(state.household.name);
  const [newName, setNewName] = useState("");
  const [inviteToken, setInviteToken] = useState("");
  const [inviteRole, setInviteRole] = useState("adult");
  const [inviteLink, setInviteLink] = useState("");
  const [telegramInvite, setTelegramInvite] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const owner = state.member.role === "owner";
  const load = async () => {
    const [memberResult, inviteResult] = await Promise.all([
      api<{ items: Member[] }>("/household/members"),
      owner
        ? api<{ items: Invite[] }>("/household/invites")
        : Promise.resolve({ items: [] }),
    ]);
    setMembers(memberResult.items);
    setInvites(inviteResult.items);
  };
  useEffect(() => {
    let current = true;
    void Promise.all([
      api<{ items: Member[] }>("/household/members"),
      owner
        ? api<{ items: Invite[] }>("/household/invites")
        : Promise.resolve({ items: [] }),
    ])
      .then(([m, i]) => {
        if (current) {
          setMembers(m.items);
          setInvites(i.items);
        }
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      });
    return () => {
      current = false;
    };
  }, [owner]);
  const run = async (
    action: () => Promise<void>,
    success = t("householdsettings.saved"),
  ) => {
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
          <Home size={21} />
          <div>
            <h2>{t("householdsettings.your_household")}</h2>
            <p>
              {t(
                "householdsettings.one_shared_space_with_a_separate_account_for_each_person",
              )}
            </p>
          </div>
        </div>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const settings = await api<HouseholdSettings>(
                "/household/settings",
              );
              await api("/household/settings", {
                ...settings,
                name,
                locale,
                timezone,
                currency,
              });
              await onReload();
            }, t("householdsettings.household_settings_updated"));
          }}
        >
          <label className="field grow">
            {t("householdsettings.household_name")}
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              maxLength={100}
              disabled={!owner}
            />
          </label>
          {owner && (
            <button className="button secondary" disabled={busy}>
              {t("householdsettings.save_household_settings")}
            </button>
          )}
        </form>
        <div className="form-columns">
          <label className="field">
            {t("householdsettings.household_language")}
            <select
              disabled={!owner}
              value={locale}
              onChange={(e) => setLocale(e.target.value)}
            >
              {(account?.config?.locales || defaultConfig.locales)
                .filter((l) => availableLocales.includes(l))
                .map((l) => (
                  <option value={l} key={l}>
                    {languageName(l)}
                  </option>
                ))}
            </select>
          </label>
          <label className="field">
            {t("householdsettings.time_zone")}
            <input
              value={timezone}
              disabled={!owner}
              onChange={(e) => setTimezone(e.target.value)}
              list="time-zones"
              maxLength={64}
            />
            <datalist id="time-zones">
              {Intl.supportedValuesOf("timeZone").map((zone) => (
                <option key={zone}>{zone}</option>
              ))}
            </datalist>
          </label>
          <label className="field">
            {t("householdsettings.currency")}
            <select
              disabled={!owner}
              value={currency}
              onChange={(e) => setCurrency(e.target.value)}
            >
              {Intl.supportedValuesOf("currency").map((code) => (
                <option key={code}>{code}</option>
              ))}
            </select>
          </label>
        </div>
        <p className="panel-footnote">
          {t(
            "householdsettings.save_the_household_settings_above_to_apply_language_time_z",
          )}
        </p>
        <div className="connection-note">
          <Users size={18} />
          <span>
            {t(
              "householdsettings.sign_in_with_your_account_on_another_device_to_see_the_sam",
            )}
          </span>
        </div>
      </section>
      <section className="panel settings-panel">
        <div className="settings-title">
          <Users size={21} />
          <div>
            <h2>{t("householdsettings.the_people_at_home")}</h2>
            <p>
              {t(
                "householdsettings.owners_manage_access_adults_shape_spaces_members_use_share",
              )}
            </p>
          </div>
        </div>
        <div className="management-list">
          {members.map((member) => (
            <div className="management-row" key={member.id}>
              <span className="avatar">
                {(member.name || member.username)[0].toUpperCase()}
              </span>
              <div className="grow">
                <strong>
                  {member.name || member.username}
                  {member.id === state.member.id
                    ? t("householdsettings.you")
                    : ""}
                </strong>
                <small>
                  @{member.username} ·{" "}
                  {member.is_active
                    ? t("connections.active")
                    : t("householdsettings.access_removed")}
                </small>
              </div>
              {owner && member.id !== state.member.id ? (
                <>
                  <select
                    aria-label={t("householdsettings.role_for_value", {
                      value1: member.name,
                    })}
                    value={member.role}
                    disabled={busy || !member.is_active}
                    onChange={(e) =>
                      void run(async () => {
                        await api(`/household/members/${member.id}`, {
                          role: e.target.value,
                          is_active: member.is_active,
                        });
                        await load();
                        await onReload();
                      }, t("householdsettings.member_role_updated"))
                    }
                  >
                    {["owner", ...roles].map((role) => (
                      <option key={role} value={role}>
                        {t(`roles.${role}`, { defaultValue: role })}
                      </option>
                    ))}
                  </select>
                  <button
                    className="button text"
                    disabled={busy}
                    onClick={() =>
                      void run(
                        async () => {
                          await api(`/household/members/${member.id}`, {
                            role: member.role,
                            is_active: !member.is_active,
                          });
                          await load();
                        },
                        member.is_active
                          ? t("householdsettings.household_access_removed")
                          : t("householdsettings.household_access_restored"),
                      )
                    }
                  >
                    {member.is_active
                      ? t("householdsettings.remove_access")
                      : t("householdsettings.restore_access")}
                  </button>
                </>
              ) : (
                <span className="role-badge">
                  {t(`roles.${member.role}`, { defaultValue: member.role })}
                </span>
              )}
            </div>
          ))}
        </div>
        {owner && (
          <>
            <hr />
            <h3>{t("householdsettings.invite_someone_home")}</h3>
            <p>
              {t(
                "householdsettings.create_a_one_use_invitation_the_recipient_can_join_with_an",
              )}
            </p>
            <div className="inline-form">
              <label className="field grow">
                {t("householdsettings.their_role")}
                <select
                  value={inviteRole}
                  onChange={(e) => setInviteRole(e.target.value)}
                >
                  {roles.map((role) => (
                    <option key={role} value={role}>
                      {t(`roles.${role}`, { defaultValue: role })}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="button primary"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    const created = await api<{ token: string }>(
                      "/household/invites",
                      { role: inviteRole },
                    );
                    const url = new URL(window.location.origin);
                    url.searchParams.set("invite", created.token);
                    setInviteLink(url.toString());
                    const tg = account?.config?.telegram;
                    setTelegramInvite(
                      tg?.enabled
                        ? telegramLink(
                            tg.bot_username,
                            tg.app_name,
                            `inv_${created.token}`,
                          )
                        : "",
                    );
                    await load();
                  }, t("householdsettings.invitation_created"))
                }
              >
                <Link size={16} />
                {t("householdsettings.create_invitation")}
              </button>
            </div>
            {inviteLink && (
              <SecretReveal
                title={t("householdsettings.your_invitation_link")}
                value={inviteLink}
                detail={t(
                  "householdsettings.copy_this_link_now_and_share_it_privately_use_your_server_",
                )}
              />
            )}
            {telegramInvite && (
              <SecretReveal
                title={t("telegram.invite_link")}
                value={telegramInvite}
                detail={t("telegram.invite_detail")}
              />
            )}
            {invites.length > 0 && (
              <div className="management-list compact-list">
                {invites.map((invite) => (
                  <div className="management-row" key={invite.id}>
                    <div className="grow">
                      <strong>
                        {t("householdsettings.invitation_role", {
                          role: t(`roles.${invite.role}`),
                        })}
                      </strong>
                      <small>
                        {t("householdsettings.expires")}{" "}
                        {formatDate(invite.expires_at, state.household, true)}
                      </small>
                    </div>
                    <span className="subtle">
                      {invite.revoked_at
                        ? t("connections.revoked")
                        : invite.accepted_at
                          ? t("householdsettings.accepted")
                          : t("householdsettings.waiting")}
                    </span>
                    {!invite.revoked_at && !invite.accepted_at && (
                      <button
                        className="button text"
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            await api(
                              `/household/invites/${invite.id}/revoke`,
                              {},
                            );
                            await load();
                          }, t("householdsettings.invitation_revoked"))
                        }
                      >
                        {t("connections.revoke")}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </section>
      <section className="panel settings-panel">
        <h2>{t("householdsettings.your_other_households")}</h2>
        <p>
          {t(
            "householdsettings.your_account_can_belong_to_more_than_one_household_data_an",
          )}
        </p>
        <div className="management-list">
          {account?.households.map((household) => (
            <div key={household.id} className="management-row">
              <Home size={19} />
              <div className="grow">
                <strong>{household.name}</strong>
                <small>
                  {t(`roles.${household.role}`, {
                    defaultValue: household.role,
                  })}
                </small>
              </div>
              {household.id === state.household.id ? (
                <span className="role-badge">
                  {t("householdsettings.current")}
                </span>
              ) : (
                <button
                  className="button secondary"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      await onHouseholdChange(() =>
                        api("/households/switch", {
                          household_id: household.id,
                        }),
                      );
                    })
                  }
                >
                  {t("householdsettings.switch_household")}
                </button>
              )}
            </div>
          ))}
        </div>
        <hr />
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              await onHouseholdChange(() =>
                api("/households", { name: newName }),
              );
            });
          }}
        >
          <label className="field grow">
            {t("householdsettings.create_another_household")}
            <input
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={t(
                "householdsettings.family_weekend_home_or_shared_apartment",
              )}
              maxLength={100}
              required
            />
          </label>
          <button className="button secondary" disabled={busy}>
            <Plus size={16} />
            {t("householdonboarding.create_household")}
          </button>
        </form>
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            let token = inviteToken.trim();
            try {
              token = new URL(token).searchParams.get("invite") || token;
            } catch {
              /* A raw invite token is also accepted. */
            }
            void run(async () => {
              await onHouseholdChange(() => api("/invites/accept", { token }));
            });
          }}
        >
          <label className="field grow">
            {t("householdsettings.join_with_an_invitation")}
            <input
              value={inviteToken}
              onChange={(e) => setInviteToken(e.target.value)}
              placeholder={t(
                "householdsettings.paste_an_invitation_link_or_code",
              )}
              autoComplete="off"
              required
            />
          </label>
          <button className="button secondary" disabled={busy}>
            <Link size={16} />
            {t("householdonboarding.join_household")}
          </button>
        </form>
      </section>
      {account && (
        <HouseholdLifecycle
          state={state}
          account={account}
          onChange={onHouseholdChange}
        />
      )}
    </div>
  );
}
