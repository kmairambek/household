import { useEffect, useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { errorText } from "../utils";
import type { Account } from "../types";
export type Proof = Record<string, string> | null;
export function SensitiveProof({
  account,
  purpose,
  householdId,
  onProof,
}: {
  account: Account;
  purpose:
    | "account_delete"
    | "household_delete"
    | "household_restore"
    | "password_set";
  householdId?: string;
  onProof: (proof: Proof) => void;
}) {
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState<{
    token: string;
    expires_at: string;
    confirmed: boolean;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const hasPassword = account.user.has_password !== false;
  useEffect(() => {
    onProof(
      hasPassword && password
        ? { current_password: password }
        : confirmation?.confirmed
          ? { confirmation_token: confirmation.token, current_password: "" }
          : null,
    );
  }, [password, hasPassword, confirmation, onProof]);
  useEffect(() => {
    if (!confirmation) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      if (Date.parse(confirmation.expires_at) <= Date.now()) {
        setConfirmation(null);
        setError(t("lifecycle.confirmation_expired"));
        return;
      }
      if (!confirmation.confirmed) {
        try {
          const result = await api<{ confirmed: boolean; expires_at: string }>(
            "/telegram/confirmation/status",
            { token: confirmation.token },
            controller.signal,
          );
          if (!controller.signal.aborted && result.confirmed) {
            setConfirmation({ ...confirmation, ...result });
            return;
          }
        } catch (error) {
          if (!controller.signal.aborted) setError(errorText(error));
        }
      }
      if (!controller.signal.aborted)
        timer = setTimeout(() => void poll(), 3000);
    };
    timer = setTimeout(() => void poll(), 1500);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [confirmation]);
  return (
    <div className="sensitive-proof">
      {hasPassword ? (
        <label className="field">
          {t("accountsettings.current_password")}
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            maxLength={200}
          />
        </label>
      ) : (
        <>
          <p>{t("lifecycle.telegram_proof")}</p>
          {!account.telegram?.dm_ready && (
            <p>{t("lifecycle.start_bot_first")}</p>
          )}
          <button
            type="button"
            className="button secondary"
            disabled={
              busy || !account.telegram?.dm_ready || Boolean(confirmation)
            }
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                setConfirmation(
                  await api("/telegram/confirmation", {
                    purpose,
                    ...(householdId ? { household_id: householdId } : {}),
                  }),
                );
              } catch (error) {
                setError(errorText(error));
              } finally {
                setBusy(false);
              }
            }}
          >
            {t("lifecycle.request_confirmation")}
          </button>
          {confirmation && (
            <p role="status">
              {t(
                confirmation.confirmed
                  ? "lifecycle.confirmed"
                  : "lifecycle.waiting_confirmation",
              )}
            </p>
          )}
        </>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
