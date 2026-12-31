import { t } from "../i18n";
import { useState } from "react";
import { api } from "../api";
import {
  applyLocale,
  availableLocales,
  defaultConfig,
  languageName,
} from "../i18n";
import { errorText } from "../utils";
import type { Account } from "../types";
export function LocalePreferences({
  account,
  reload,
}: {
  account: Account | null;
  reload: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const offered = account?.config?.locales ?? defaultConfig.locales;
  return (
    <section className="locale-preferences">
      <h2>{t("localepreferences.language")}</h2>
      <p>
        {t(
          "localepreferences.your_language_follows_your_account_across_devices_househol",
        )}
      </p>
      <label className="field">
        {t("localepreferences.your_language")}
        <select
          value={account?.preferences?.locale ?? ""}
          disabled={busy}
          onChange={async (e) => {
            setBusy(true);
            setError("");
            try {
              const result = await api<{ resolved_locale: string }>(
                "/account/preferences",
                { locale: e.target.value },
              );
              applyLocale(result.resolved_locale);
              await reload();
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          <option value="">
            {t("localepreferences.use_household_language")}
          </option>
          {offered
            .filter((locale) => availableLocales.includes(locale))
            .map((locale) => (
              <option key={locale} value={locale}>
                {languageName(locale)}
              </option>
            ))}
        </select>
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <hr />
    </section>
  );
}
