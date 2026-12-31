import { useEffect, useState } from "react";
import { ExternalLink, ShieldCheck } from "lucide-react";
import { api } from "../api";
import { t } from "../i18n";
import type { CloudRequest, OwnAccount, State } from "../types";
import { errorText } from "../utils";
import { PolicyNote, SentRequest, sentLabel } from "./SentRequest";

type Receipt = Omit<CloudRequest, "parts" | "raw" | "answer" | "size">;

/** Where one person lets their own messages go, inside what the owner allows. */
export function Privacy({
  state,
  onReload,
}: {
  state: State;
  onReload: () => Promise<void>;
}) {
  const agent = state.agent;
  const [account, setAccount] = useState<OwnAccount | null>(null);
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  const [opened, setOpened] = useState<CloudRequest | null>(null);
  const [signIn, setSignIn] = useState<string | null>(null);
  const [address, setAddress] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const modes = agent.modes ?? [];
  const ownAllowed = modes.includes("account");
  useEffect(() => {
    const abort = new AbortController();
    void api<{ items: Receipt[] }>("/agent/receipts", undefined, abort.signal)
      .then((result) => setReceipts(result.items))
      .catch(() => {});
    if (ownAllowed)
      void api<OwnAccount>("/agent/account", undefined, abort.signal)
        .then(setAccount)
        .catch(() => {});
    return () => abort.abort();
  }, [state.household.id, state.member.id, ownAllowed]);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const save = (mode: string, preview: boolean) =>
    run(async () => {
      await api("/agent/privacy", { mode, preview });
      await onReload();
    });
  const mode = agent.mode ?? "";
  const preview = agent.preview ?? true;
  const choices = [
    "",
    ...modes.filter((item) => item !== "account" || account?.connected),
    "off",
  ];
  if (mode && !choices.includes(mode)) choices.push(mode);
  const mayUseCloud = modes.includes("cloud") || ownAllowed;
  return (
    <section className="panel settings-panel" aria-labelledby="privacy-title">
      <div className="settings-title">
        <ShieldCheck size={22} />
        <div>
          <h2 id="privacy-title">{t("privacy.title")}</h2>
          <p>{t("privacy.detail")}</p>
        </div>
      </div>
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {modes.length === 0 ? (
        <p>{t("privacy.owner_turned_off")}</p>
      ) : (
        <fieldset className="choice-list" disabled={busy}>
          <legend>{t("privacy.where")}</legend>
          {choices.map((item) => (
            <label key={item} className="choice">
              <input
                type="radio"
                name="ai-mode"
                checked={mode === item}
                onChange={() => void save(item, preview)}
              />
              <span>
                <strong>{t(`privacy.mode_${item || "household"}`)}</strong>
                <small>{t(`privacy.mode_${item || "household"}_detail`)}</small>
              </span>
            </label>
          ))}
        </fieldset>
      )}
      {mode && mode !== "off" && !agent.enabled && modes.length > 0 && (
        <p className="error" role="alert">
          {t("privacy.no_longer_allowed")}
        </p>
      )}
      {agent.cloud && agent.enabled && agent.policy && (
        <div className="connection-note">
          <ShieldCheck size={18} />
          <PolicyNote policy={agent.policy} />
        </div>
      )}
      {mayUseCloud && (
        <label className="field checkbox-field consent-field">
          <input
            type="checkbox"
            checked={preview}
            disabled={busy}
            onChange={(e) => void save(mode, e.target.checked)}
          />
          <span>{t("privacy.preview")}</span>
        </label>
      )}
      <p className="subtle">{t("privacy.telegram")}</p>
      {ownAllowed && account && (
        <div className="own-account">
          <h3>{t("privacy.own_title")}</h3>
          <p className="subtle">{t("privacy.own_detail")}</p>
          {account.connected ? (
            <div className="button-row">
              <label className="field">
                {t("connections.model")}
                <select
                  value={account.model}
                  disabled={busy}
                  onChange={(e) =>
                    void run(async () => {
                      setAccount(
                        await api<OwnAccount>("/agent/account/model", {
                          model: e.target.value,
                        }),
                      );
                      await onReload();
                    })
                  }
                >
                  {account.models.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className="button text"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    setAccount(
                      await api<OwnAccount>("/agent/account/disconnect", {}),
                    );
                    await onReload();
                  })
                }
              >
                {t("privacy.own_disconnect")}
              </button>
            </div>
          ) : signIn ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void run(async () => {
                  setAccount(
                    await api<OwnAccount>("/agent/account/finish", { address }),
                  );
                  setSignIn(null);
                  setAddress("");
                });
              }}
            >
              <p>
                <a href={signIn} target="_blank" rel="noreferrer">
                  <ExternalLink size={14} /> {t("privacy.own_open")}
                </a>
              </p>
              <label className="field">
                {t("privacy.own_address")}
                <input
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
              </label>
              <p className="subtle">{t("privacy.own_address_detail")}</p>
              <div className="button-row">
                <button
                  className="button secondary"
                  disabled={busy || !address.trim()}
                >
                  {t("privacy.own_finish")}
                </button>
                <button
                  type="button"
                  className="button text"
                  disabled={busy}
                  onClick={() =>
                    void run(async () => {
                      const now = await api<OwnAccount>("/agent/account");
                      setAccount(now);
                      if (now.connected) setSignIn(null);
                    })
                  }
                >
                  {t("privacy.own_check")}
                </button>
              </div>
            </form>
          ) : (
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  const started = await api<{ url: string }>(
                    "/agent/account/start",
                    {},
                  );
                  setSignIn(started.url);
                })
              }
            >
              {t("privacy.own_connect")}
            </button>
          )}
        </div>
      )}
      {(mayUseCloud || receipts.length > 0) && (
        <details className="receipts">
          <summary>{t("privacy.receipts", { count: receipts.length })}</summary>
          <p className="subtle">{t("privacy.receipts_detail")}</p>
          <div className="management-list">
            {receipts.map((item) => (
              <div key={item.id}>
                <div className="management-row">
                  <div className="grow">
                    <strong>{sentLabel(item, state.household)}</strong>
                    <small>{t(`privacy.status_${item.status}`)}</small>
                  </div>
                  <button
                    type="button"
                    className="button text"
                    disabled={busy}
                    aria-expanded={opened?.id === item.id}
                    onClick={() =>
                      opened?.id === item.id
                        ? setOpened(null)
                        : void run(async () =>
                            setOpened(
                              await api<CloudRequest>(
                                `/agent/receipts/${item.id}`,
                              ),
                            ),
                          )
                    }
                  >
                    {opened?.id === item.id
                      ? t("privacy.hide_text")
                      : t("privacy.show_text")}
                  </button>
                </div>
                {opened?.id === item.id && <SentRequest request={opened} />}
              </div>
            ))}
          </div>
          {receipts.length > 0 && (
            <button
              type="button"
              className="button text"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await api("/agent/receipts/forget", {});
                  setReceipts([]);
                  setOpened(null);
                })
              }
            >
              {t("privacy.forget")}
            </button>
          )}
        </details>
      )}
    </section>
  );
}
