import { t } from "../i18n";
import { accentNames, paletteFor, paletteStyle } from "../themes";
import type { Accent, Scheme } from "../themes";
export function ThemeSwatches({
  value,
  onChange,
  scheme = "light",
  disabled = false,
}: {
  value: string;
  onChange: (value: Accent) => void;
  scheme?: Scheme;
  disabled?: boolean;
}) {
  return (
    <fieldset className="palette-picker" disabled={disabled}>
      <legend>{t("themes.accent")}</legend>
      <div className="palette-grid">
        {accentNames.map((name) => (
          <label
            key={name}
            className={`palette-option ${name === value ? "chosen" : ""}`}
            style={paletteStyle(paletteFor(name, scheme))}
          >
            <input
              type="radio"
              name="theme-accent"
              value={name}
              checked={name === value}
              onChange={() => onChange(name)}
            />
            <span className="palette-preview" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>{t(`themes.${name}`)}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
