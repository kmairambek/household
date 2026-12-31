import { useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { errorText } from "../utils";
import type { Account } from "../types";
import { SensitiveProof } from "./SensitiveProof";
import type { Proof } from "./SensitiveProof";
export function PasswordSetup({
  account,
  reload,
}: {
  account: Account;
  reload: () => Promise<void>;
}) {
  const [proof, setProof] = useState<Proof>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <section className="panel settings-panel">
      <h2>{t("telegram.set_password")}</h2>
      <p>{t("telegram.password_later")}</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <form
        onSubmit={async (event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          if (data.get("new_password") !== data.get("confirm_password")) {
            setError(t("accountsettings.the_new_passwords_do_not_match"));
            return;
          }
          if (!proof) return;
          setBusy(true);
          setError("");
          try {
            await api("/account/password", {
              ...proof,
              new_password: data.get("new_password"),
            });
            await reload();
          } catch (error) {
            setError(errorText(error));
          } finally {
            setBusy(false);
          }
        }}
      >
        <SensitiveProof
          account={account}
          purpose="password_set"
          onProof={setProof}
        />
        <label className="field">
          {t("accountsettings.new_password")}
          <input
            name="new_password"
            type="password"
            minLength={12}
            maxLength={200}
            required
            autoComplete="new-password"
          />
        </label>
        <label className="field">
          {t("accountsettings.confirm_new_password")}
          <input
            name="confirm_password"
            type="password"
            minLength={12}
            maxLength={200}
            required
            autoComplete="new-password"
          />
        </label>
        <button className="button primary" disabled={busy || !proof}>
          {t("telegram.set_password")}
        </button>
      </form>
    </section>
  );
}
