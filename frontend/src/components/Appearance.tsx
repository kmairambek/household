import { t } from "../i18n";
import { useEffect, useState } from "react";
import { OfflineSettings } from "./OfflineSettings";
import type { Mutate, State, Account } from "../types";
import { errorText } from "../utils";
import { LocalePreferences } from "./LocalePreferences";
import { ThemeSwatches } from "./ThemeSwatches";
import { api } from "../api";
import { isTelegram } from "../telegram";
import { paletteFor, paletteStyle } from "../themes";
export function Appearance({
  state,
  theme,
  canConfigure,
  mutate,
  setError,
  account,
  reload,
}: {
  state: State;
  theme?: Record<string, unknown>;
  canConfigure: boolean;
  mutate: Mutate;
  setError: (error: string) => void;
  account: Account | null;
  reload: () => Promise<void>;
}) {
  const [accent, setAccent] = useState(String(theme?.accent || "teal"));
  const [scheme, setScheme] = useState(String(theme?.scheme || "light"));
  const [density, setDensity] = useState(
    String(theme?.density || "comfortable"),
  );
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setAccent(String(theme?.accent || "teal"));
    setScheme(String(theme?.scheme || "light"));
    setDensity(String(theme?.density || "comfortable"));
  }, [theme?.accent, theme?.scheme, theme?.density]);
  const preview = paletteFor(accent, scheme === "dark" ? "dark" : "light");
  return (
    <section className="panel settings-panel">
      <LocalePreferences account={account} reload={reload} />
      <h2>{t("appearance.a_space_that_feels_like_you")}</h2>
      <p>{t("themes.personal_detail")}</p>
      <label className="field">
        {t("themes.personal_scheme")}
        <select
          value={account?.preferences?.theme_scheme || "inherit"}
          disabled={busy}
          onChange={async (event) => {
            setBusy(true);
            try {
              await api("/account/preferences", {
                ...account?.preferences,
                theme_scheme: event.target.value,
              });
              await reload();
            } catch (error) {
              setError(errorText(error));
            } finally {
              setBusy(false);
            }
          }}
        >
          {["inherit", "light", "dark", "auto"].map((item) => (
            <option key={item} value={item}>
              {t(`themes.${item}`)}
            </option>
          ))}
        </select>
      </label>
      <hr />
      <h3>{t("themes.household_theme")}</h3>
      <p>{t("themes.household_detail")}</p>
      <form
        onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true);
          setSaved(false);
          try {
            await mutate(
              [{ op: "ui.set_theme", scheme, accent, density }],
              t("themes.updated"),
            );
            setSaved(true);
          } catch (error) {
            setError(errorText(error));
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="form-columns">
          <label className="field">
            {t("themes.default_scheme")}
            <select
              value={scheme}
              disabled={!canConfigure || busy}
              onChange={(event) => {
                setScheme(event.target.value);
                setSaved(false);
              }}
            >
              {["light", "dark", "auto"].map((item) => (
                <option key={item} value={item}>
                  {t(`themes.${item}`)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            {t("themes.density")}
            <select
              value={density}
              disabled={!canConfigure || busy}
              onChange={(event) => {
                setDensity(event.target.value);
                setSaved(false);
              }}
            >
              {["comfortable", "compact"].map((item) => (
                <option key={item} value={item}>
                  {t(`themes.${item}`)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <ThemeSwatches
          value={accent}
          onChange={(value) => {
            setAccent(value);
            setSaved(false);
          }}
          scheme={scheme === "dark" ? "dark" : "light"}
          disabled={!canConfigure || busy}
        />
        <div
          className="theme-live-preview"
          style={paletteStyle(preview)}
          aria-label={t("themes.preview")}
        >
          <span className="pill">{t("themes.preview")}</span>
          <h3>{state.household.name}</h3>
          <p>{t("themes.preview_detail")}</p>
          <span className="button primary">{t("themes.preview_action")}</span>
        </div>
        {canConfigure && (
          <button className="button primary" disabled={busy}>
            {t("themes.save")}
          </button>
        )}
        {saved && (
          <p role="status" className="success-note">
            {t("themes.updated")}
          </p>
        )}
      </form>
      <hr />
      <h3>{t("appearance.runtime")}</h3>
      <p>
        {t("appearance.runtime_detail", {
          version: state.household.version,
          role: t(`roles.${state.member.role}`),
        })}
      </p>
      {!isTelegram() && (
        <OfflineSettings account={account} state={state} reload={reload} />
      )}
    </section>
  );
}
