import i18n, { t } from "../i18n";
import type { InstallationConfig } from "../types";

/** The computer's own timezone, unless whoever runs the server chose one for everybody. */
export function likelyTimezone(config: InstallationConfig) {
  const here = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return config.default_timezone === "UTC"
    ? here || "UTC"
    : config.default_timezone;
}

/** What a new household needs to know about where the family lives. The form sends it by its names. */
export function HomeBasics({ config }: { config: InstallationConfig }) {
  return (
    <div className="form-columns">
      <input type="hidden" name="locale" value={i18n.language} />
      <label className="field">
        {t("householdsettings.time_zone")}
        <input
          name="timezone"
          required
          defaultValue={likelyTimezone(config)}
          list="all-time-zones"
          maxLength={64}
        />
        <datalist id="all-time-zones">
          {Intl.supportedValuesOf("timeZone").map((zone) => (
            <option key={zone}>{zone}</option>
          ))}
        </datalist>
      </label>
      <label className="field">
        {t("householdsettings.currency")}
        <select name="currency" defaultValue={config.default_currency}>
          {Intl.supportedValuesOf("currency").map((code) => (
            <option key={code}>{code}</option>
          ))}
        </select>
      </label>
    </div>
  );
}
