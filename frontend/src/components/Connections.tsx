import { t } from "../i18n";
import { TelegramConnections } from "./TelegramSettings";
import { useEffect, useState } from "react";
import {
  Check,
  CircleCheck,
  KeyRound,
  Plug,
  Radio,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api } from "../api";
import { errorText, formatDate } from "../utils";
import { SecretReveal } from "./HouseholdSettings";
import { OutsideAssistants } from "./OutsideAssistants";
import { Privacy } from "./Privacy";
import type { HouseholdSettings, State } from "../types";
type Provider = {
  id: string;
  label: string;
  enabled: boolean;
  models: { id: string; label: string }[];
  disclosure: string;
};
type Token = {
  id: string;
  label: string;
  scopes: string[];
  expires_at: string;
  created_at: string;
  last_used_at?: string | null;
  revoked_at?: string | null;
  assistant?: boolean;
};
type Webhook = {
  id: string;
  label: string;
  url: string;
  events: string[];
  enabled: boolean;
  created_at: string;
};
type Delivery = {
  id: string;
  event: string;
  status: string;
  attempts: number;
  response_status: number | null;
  created_at: string;
  last_error: string;
};
type Probe = {
  provider: string;
  model: string;
  ready: boolean;
  status: string;
  available_models: string[];
  message: string;
};
export function Connections({
  state,
  onReload,
}: {
  state: State;
  onReload: () => Promise<void>;
}) {
  const owner = state.member.role === "owner";
  const canToken = ["owner", "adult"].includes(state.member.role);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [settings, setSettings] = useState<HouseholdSettings>({
    name: state.household.name,
    cloud_enabled: state.household.cloud_enabled,
    cloud_records_enabled: state.household.cloud_records_enabled ?? false,
    ai_provider: "inherit",
    ai_model: "",
  });
  const [tokens, setTokens] = useState<Token[]>([]);
  const [hooks, setHooks] = useState<Webhook[]>([]);
  const [allowedUrls, setAllowedUrls] = useState<string[]>([]);
  const [probe, setProbe] = useState<Probe | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [secret, setSecret] = useState<{ kind: string; value: string } | null>(
    null,
  );
  const [delivery, setDelivery] = useState<{
    id: string;
    items: Delivery[];
  } | null>(null);
  const [tokenWrite, setTokenWrite] = useState(false);
  const [webhookUrl, setWebhookUrl] = useState("");
  const loadConnections = async () => {
    if (!canToken) return;
    const [t, h] = await Promise.all([
      api<{ items: Token[] }>("/household/tokens"),
      owner
        ? api<{ items: Webhook[]; allowed_urls: string[] }>(
            "/household/webhooks",
          )
        : Promise.resolve({ items: [], allowed_urls: [] }),
    ]);
    setTokens(t.items);
    setHooks(h.items);
    setAllowedUrls(h.allowed_urls || []);
  };
  useEffect(() => {
    let current = true;
    void Promise.all([
      api<{ providers: Provider[] }>("/agent/providers"),
      api<HouseholdSettings>("/household/settings"),
      canToken
        ? api<{ items: Token[] }>("/household/tokens")
        : Promise.resolve({ items: [] }),
      owner
        ? api<{ items: Webhook[]; allowed_urls: string[] }>(
            "/household/webhooks",
          )
        : Promise.resolve({ items: [], allowed_urls: [] }),
    ])
      .then(([p, s, t, h]) => {
        if (current) {
          setProviders(p.providers);
          setSettings(s);
          setTokens(t.items);
          setHooks(h.items);
          setAllowedUrls(h.allowed_urls || []);
          setWebhookUrl(h.allowed_urls?.[0] || "");
        }
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      });
    return () => {
      current = false;
    };
  }, [owner, canToken]);
  const run = async (action: () => Promise<void>, success = "") => {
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
  const selected = providers.find((p) => p.id === settings.ai_provider);
  const models = selected?.models || [];
  return (
    <div className="settings-stack">
      {owner && <TelegramConnections />}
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
          <Sparkles size={22} />
          <div>
            <h2>{t("connections.your_assistant")}</h2>
            <p>
              {t(
                "connections.choose_how_your_household_connects_to_intelligence",
              )}
            </p>
          </div>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              await api("/household/settings", settings);
              await onReload();
              setProbe(null);
            }, t("connections.assistant_preferences_saved"));
          }}
        >
          <div className="form-columns">
            <label className="field">
              {t("connections.connection")}
              <select
                disabled={!owner || busy}
                value={settings.ai_provider}
                onChange={(e) => {
                  const provider = providers.find(
                    (p) => p.id === e.target.value,
                  );
                  setSettings({
                    ...settings,
                    ai_provider: e.target.value,
                    ai_model: provider?.models[0]?.id || "",
                  });
                  setProbe(null);
                }}
              >
                <option value="inherit">
                  {t("connections.installation_default")}
                </option>
                {providers.map((p) => (
                  <option key={p.id} value={p.id} disabled={!p.enabled}>
                    {t(`provider.${p.id}`, { defaultValue: p.label })}
                    {!p.enabled ? t("connections.not_configured") : ""}
                  </option>
                ))}
                <option value="disabled">
                  {t("connections.assistant_off")}
                </option>
              </select>
            </label>
            <label className="field">
              {t("connections.model")}
              <input
                disabled={!owner || busy || settings.ai_provider === "disabled"}
                value={settings.ai_model}
                onChange={(e) =>
                  setSettings({ ...settings, ai_model: e.target.value })
                }
                list="available-models"
                placeholder={t("connections.use_connection_default")}
                maxLength={120}
              />
              <datalist id="available-models">
                {models.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </datalist>
            </label>
          </div>
          <div className="connection-note">
            <ShieldCheck size={18} />
            <span>
              {t(
                `disclosure.${(selected?.id || state.agent.provider) === "cloud" && settings.cloud_records_enabled ? "cloud_records" : selected?.id || state.agent.provider}`,
                {
                  defaultValue: selected?.disclosure || state.agent.disclosure,
                },
              )}
            </span>
          </div>
          {settings.ai_provider === "mock" && (
            <p className="subtle">
              {t(
                "connections.the_local_simulator_uses_a_fixed_set_of_examples_it_exerci",
              )}
            </p>
          )}
          <label className="field checkbox-field consent-field">
            <input
              type="checkbox"
              checked={settings.cloud_enabled}
              disabled={!owner || busy}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  cloud_enabled: e.target.checked,
                  cloud_records_enabled:
                    e.target.checked && settings.cloud_records_enabled,
                })
              }
            />
            <span>
              {t(
                "connections.allow_this_household_to_use_an_operator_configured_cloud_m",
              )}
            </span>
          </label>
          <label className="field checkbox-field consent-field">
            <input
              type="checkbox"
              checked={settings.cloud_records_enabled ?? false}
              disabled={!owner || busy || !settings.cloud_enabled}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  cloud_records_enabled: e.target.checked,
                })
              }
            />
            <span>{t("connections.allow_cloud_records")}</span>
          </label>
          {owner && (
            <div className="button-row">
              <button className="button primary" disabled={busy}>
                {t("connections.save_assistant_settings")}
              </button>
              <button
                type="button"
                className="button secondary"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    const result = await api<Probe>("/agent/probe", {
                      provider: settings.ai_provider,
                      model: settings.ai_model,
                    });
                    setProbe(result);
                  })
                }
              >
                <Radio size={16} />
                {t("connections.test_connection")}
              </button>
            </div>
          )}
          {probe && (
            <div
              className={`probe-result ${probe.ready ? "ready" : ""}`}
              role="status"
            >
              <CircleCheck size={18} />
              <div>
                <strong>
                  {probe.ready
                    ? t("connections.connection_verified")
                    : t("connections.connection_needs_attention")}
                </strong>
                <p>
                  {t(`connections.probe_${probe.status}`, {
                    defaultValue: probe.message,
                  })}
                </p>
                {probe.available_models.length > 0 && (
                  <small>
                    {t("connections.available")}{" "}
                    {probe.available_models.join(", ")}
                  </small>
                )}
              </div>
            </div>
          )}
          {!owner && (
            <p className="panel-footnote">
              {t(
                "connections.a_household_owner_can_change_connections_and_cloud_permiss",
              )}
            </p>
          )}
        </form>
      </section>
      <Privacy state={state} onReload={onReload} />
      {canToken && (
        <>
          <OutsideAssistants
            owner={owner}
            allowed={settings.outside_assistants ?? false}
            busy={busy}
            onAllow={(outside_assistants) =>
              void run(
                async () => {
                  // Only this switch is saved, not what else is being edited above.
                  const saved = await api<HouseholdSettings>(
                    "/household/settings",
                  );
                  await api("/household/settings", {
                    ...saved,
                    outside_assistants,
                  });
                  setSettings((now) => ({ ...now, outside_assistants }));
                  await loadConnections();
                },
                t(
                  outside_assistants
                    ? "outside.turned_on"
                    : "outside.turned_off",
                ),
              )
            }
          />
          <section className="panel settings-panel">
            <div className="settings-title">
              <KeyRound size={22} />
              <div>
                <h2>{t("connections.connect_an_app_or_agent")}</h2>
                <p>
                  {t(
                    "connections.issue_a_revocable_token_scoped_to_this_household_and_your_",
                  )}
                </p>
              </div>
            </div>
            <div className="connection-note">
              <Plug size={18} />
              <span>
                {t("connections.api_address")}
                <code>{window.location.origin}/api</code>
                {t("connections.external_clients_use")}
                <code>Authorization: Bearer …</code>
                {t(
                  "connections.use_the_sdk_or_an_http_client_from_a_device_that_can_reach",
                )}
              </span>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const form = e.currentTarget;
                const values = Object.fromEntries(new FormData(form));
                void run(async () => {
                  const created = await api<{ token: string }>(
                    "/household/tokens",
                    {
                      label: values.label,
                      scopes: tokenWrite ? ["read", "write"] : ["read"],
                      expires_days: Number(values.expires_days),
                    },
                  );
                  setSecret({ kind: "token", value: created.token });
                  await loadConnections();
                  form.reset();
                  setTokenWrite(false);
                }, t("connections.access_token_created"));
              }}
            >
              <div className="form-columns">
                <label className="field">
                  {t("connections.connection_name")}
                  <input
                    name="label"
                    placeholder={t("connections.my_automation")}
                    required
                    maxLength={80}
                  />
                </label>
                <label className="field">
                  {t("connections.expires_after")}
                  <select name="expires_days" defaultValue="30">
                    <option value="7">{t("connections.7_days")}</option>
                    <option value="30">{t("connections.30_days")}</option>
                    <option value="90">{t("connections.90_days")}</option>
                  </select>
                </label>
              </div>
              <label className="field checkbox-field">
                <input
                  type="checkbox"
                  checked={tokenWrite}
                  onChange={(e) => setTokenWrite(e.target.checked)}
                />
                <span>
                  {t("connections.allow_this_connection_to_make_changes")}
                </span>
              </label>
              <button className="button secondary" disabled={busy}>
                <KeyRound size={16} />
                {t("connections.create_access_token")}
              </button>
            </form>
            {secret?.kind === "token" && (
              <SecretReveal
                title={t("connections.your_new_access_token")}
                value={secret.value}
                detail={t(
                  "connections.copy_this_token_now_it_will_not_be_shown_again_keep_it_in_",
                )}
              />
            )}
            <div className="management-list">
              {tokens.map((token) => (
                <div className="management-row" key={token.id}>
                  <KeyRound size={18} />
                  <div className="grow">
                    <strong>
                      {token.label}
                      {token.assistant ? ` · ${t("outside.badge")}` : ""}
                    </strong>
                    <small>
                      {token.scopes
                        .map((scope) =>
                          t(`scopes.${scope}`, { defaultValue: scope }),
                        )
                        .join(" + ")}{" "}
                      {t("connections.expires")}{" "}
                      {formatDate(token.expires_at, state.household)}
                      {token.last_used_at
                        ? t("connections.used_value", {
                            value1: formatDate(
                              token.last_used_at,
                              state.household,
                            ),
                          })
                        : t("connections.not_used_yet")}
                    </small>
                  </div>
                  {token.revoked_at ? (
                    <span className="subtle">{t("connections.revoked")}</span>
                  ) : (
                    <button
                      className="button text"
                      disabled={busy}
                      onClick={() =>
                        void run(async () => {
                          await api(`/household/tokens/${token.id}/revoke`, {});
                          await loadConnections();
                          setSecret(null);
                        }, t("connections.access_token_revoked"))
                      }
                    >
                      {t("connections.revoke")}
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>
          {owner && (
            <section className="panel settings-panel">
              <div className="settings-title">
                <Radio size={22} />
                <div>
                  <h2>{t("connections.send_household_events")}</h2>
                  <p>
                    {t(
                      "connections.notify_another_service_after_changes_commit_deliveries_are",
                    )}
                  </p>
                </div>
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const form = e.currentTarget;
                  const data = Object.fromEntries(new FormData(form));
                  void run(async () => {
                    const created = await api<{ secret: string }>(
                      "/household/webhooks",
                      {
                        label: data.label,
                        url: webhookUrl,
                        events: ["changes.committed"],
                      },
                    );
                    setSecret({ kind: "webhook", value: created.secret });
                    await loadConnections();
                    form.reset();
                  }, t("connections.webhook_created"));
                }}
              >
                <div className="form-columns">
                  <label className="field">
                    {t("connections.connection_name")}
                    <input
                      name="label"
                      placeholder={t("connections.home_automation")}
                      maxLength={80}
                      required
                    />
                  </label>
                  <label className="field">
                    {t("connections.delivery_address")}
                    <input
                      value={webhookUrl}
                      onChange={(e) => setWebhookUrl(e.target.value)}
                      list="webhook-urls"
                      placeholder={t(
                        "connections.https_your_service_example_events",
                      )}
                      type="url"
                      required
                      maxLength={500}
                    />
                    <datalist id="webhook-urls">
                      {allowedUrls.map((url) => (
                        <option key={url}>{url}</option>
                      ))}
                    </datalist>
                  </label>
                </div>
                <p className="subtle">
                  {t(
                    "connections.delivery_addresses_must_be_allowed_by_the_installation_ope",
                  )}
                </p>
                <button
                  className="button secondary"
                  disabled={busy || allowedUrls.length === 0}
                >
                  <Radio size={16} />
                  {t("connections.connect_webhook")}
                </button>
              </form>
              {secret?.kind === "webhook" && (
                <SecretReveal
                  title={t("connections.your_webhook_signing_secret")}
                  value={secret.value}
                  detail={t(
                    "connections.copy_this_secret_now_your_receiving_service_uses_it_to_ver",
                  )}
                />
              )}
              <div className="management-list">
                {hooks.map((hook) => (
                  <div className="webhook-item" key={hook.id}>
                    <div className="management-row">
                      <Radio size={18} />
                      <div className="grow">
                        <strong>{hook.label}</strong>
                        <small>{hook.url}</small>
                      </div>
                      <span className="role-badge">
                        {hook.enabled
                          ? t("connections.active")
                          : t("connections.paused")}
                      </span>
                    </div>
                    <div className="button-row">
                      <button
                        className="button text"
                        disabled={busy}
                        onClick={() =>
                          void run(
                            async () => {
                              await api(
                                `/household/webhooks/${hook.id}/toggle`,
                                {
                                  enabled: !hook.enabled,
                                },
                              );
                              await loadConnections();
                            },
                            hook.enabled
                              ? t("connections.webhook_paused")
                              : t("connections.webhook_enabled"),
                          )
                        }
                      >
                        {hook.enabled
                          ? t("connections.pause")
                          : t("connections.enable")}
                      </button>
                      <button
                        className="button text"
                        disabled={busy || !hook.enabled}
                        onClick={() =>
                          void run(async () => {
                            await api(
                              `/household/webhooks/${hook.id}/test`,
                              {},
                            );
                          }, t("connections.test_event_queued_refresh_deliveries_shortly_to_see_the_re"))
                        }
                      >
                        {t("connections.send_test_event")}
                      </button>
                      <button
                        className="button text"
                        disabled={busy}
                        onClick={() =>
                          void run(async () => {
                            const r = await api<{ items: Delivery[] }>(
                              `/household/webhooks/${hook.id}/deliveries`,
                            );
                            setDelivery({ id: hook.id, items: r.items });
                          })
                        }
                      >
                        {t("connections.refresh_deliveries")}
                      </button>
                    </div>
                    {delivery?.id === hook.id && (
                      <div className="delivery-list">
                        {delivery.items.length === 0 ? (
                          <p>{t("connections.no_deliveries_yet")}</p>
                        ) : (
                          delivery.items.map((item) => (
                            <div key={item.id}>
                              <strong>{item.event}</strong>
                              <span>
                                {t(`status.${item.status}`, {
                                  defaultValue: item.status,
                                })}
                                {item.response_status
                                  ? t("connections.http_value", {
                                      value1: item.response_status,
                                    })
                                  : ""}{" "}
                                · {item.attempts} {t("connections.attempts")}
                              </span>
                              <small>
                                {formatDate(
                                  item.created_at,
                                  state.household,
                                  true,
                                )}
                                {item.last_error ? ` · ${item.last_error}` : ""}
                              </small>
                            </div>
                          ))
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
