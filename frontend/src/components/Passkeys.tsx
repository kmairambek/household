import { t } from "../i18n";
import { useEffect, useState } from "react";
import { Fingerprint } from "lucide-react";
import type { Account } from "../types";
import { api } from "../api";
import { registerPasskey, passkeySupported } from "../passkeys";
import { errorText, formatDate } from "../utils";
type Passkey = {
  id: string;
  label: string;
  created_at: string;
  last_used_at: string | null;
};
export function Passkeys({ account }: { account: Account | null }) {
  const allowed =
    !account?.config?.passkey_origins?.length ||
    account.config.passkey_origins.includes(window.location.origin);
  const [items, setItems] = useState<Passkey[]>([]);
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [password, setPassword] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    void api<{ enabled: boolean; items: Passkey[] }>(
      "/account/passkeys",
      undefined,
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) {
          setItems(result.items);
          setEnabled(result.enabled);
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) setError(errorText(error));
      });
    return () => controller.abort();
  }, []);
  const load = async () =>
    setItems((await api<{ items: Passkey[] }>("/account/passkeys")).items);
  return (
    <section className="panel settings-panel">
      <h2>{t("passkeys.passkeys")}</h2>
      <p>
        {t(
          "passkeys.use_your_device_fingerprint_face_or_screen_lock_to_sign_in",
        )}
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {!enabled ? (
        <p>{t("passkeys.passkeys_are_not_enabled_on_this_installation")}</p>
      ) : !allowed ? (
        <p>
          {t("passkeys.origin", {
            origins: account?.config?.passkey_origins?.join(", "),
          })}
        </p>
      ) : !passkeySupported() ? (
        <p>
          {t(
            "passkeys.passkeys_need_https_or_localhost_and_a_supported_browser",
          )}
        </p>
      ) : (
        <>
          <label className="field">
            {t("accountsettings.current_password")}
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              maxLength={200}
            />
          </label>
          <form
            className="inline-form"
            onSubmit={async (event) => {
              event.preventDefault();
              const form = event.currentTarget;
              const label = String(new FormData(form).get("label"));
              setBusy(true);
              setError("");
              try {
                await registerPasskey(label, password);
                await load();
                form.reset();
                setPassword("");
              } catch (error) {
                setError(errorText(error));
              } finally {
                setBusy(false);
              }
            }}
          >
            <label className="field grow">
              {t("passkeys.passkey_name")}
              <input
                name="label"
                required
                maxLength={80}
                placeholder={t("passkeys.my_phone")}
              />
            </label>
            <button className="button secondary" disabled={busy || !password}>
              <Fingerprint size={16} />
              {t("passkeys.add_passkey")}
            </button>
          </form>
          <div className="management-list">
            {items.map((item) => (
              <div key={item.id} className="management-row">
                <Fingerprint size={18} />
                <div className="grow">
                  <strong>{item.label}</strong>
                  <small>
                    {item.last_used_at
                      ? formatDate(item.last_used_at, undefined, true)
                      : t("passkeys.not_used_yet")}
                  </small>
                </div>
                <button
                  className="button text"
                  disabled={busy || !password}
                  onClick={async () => {
                    setBusy(true);
                    setError("");
                    try {
                      await api(`/account/passkeys/${item.id}/revoke`, {
                        current_password: password,
                      });
                      await load();
                      setPassword("");
                    } catch (error) {
                      setError(errorText(error));
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  {t("connections.revoke")}
                </button>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}
