import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import type { InstallationConfig } from "./types";
const catalogs = import.meta.glob("./locales/*.json", { eager: true });
export const availableLocales = Object.keys(catalogs).map((path) =>
  path.split("/").at(-1)!.replace(".json", ""),
);
const resources = Object.fromEntries(
  Object.entries(catalogs).map(([path, mod]) => [
    path.split("/").at(-1)!.replace(".json", ""),
    { translation: (mod as { default: Record<string, string> }).default },
  ]),
);
export const defaultConfig: InstallationConfig = {
  locales: availableLocales,
  default_locale: "en",
  default_timezone: "UTC",
  default_currency: "USD",
  passkeys_enabled: false,
};
export function resolveLocale(
  personal: string,
  household: string,
  offered: string[],
  fallback: string,
  browser = navigator.languages,
): string {
  const supported = offered.filter((locale) =>
    availableLocales.includes(locale),
  );
  return (
    [
      personal,
      household,
      ...browser.flatMap((locale) => [locale, locale.split("-")[0]]),
    ].find((locale) => locale && supported.includes(locale)) ??
    (supported.includes(fallback) ? fallback : (supported[0] ?? "en"))
  );
}
void i18n.use(initReactI18next).init({
  resources,
  lng: resolveLocale("", "", availableLocales, "en"),
  fallbackLng: "en",
  keySeparator: false,
  interpolation: { escapeValue: false },
  initAsync: false,
});
export function applyLocale(locale: string) {
  void i18n.changeLanguage(locale);
  document.documentElement.lang = locale;
  document.documentElement.dir = i18n.dir(locale);
}
export function languageName(locale: string) {
  try {
    return (
      new Intl.DisplayNames([i18n.language], { type: "language" }).of(locale) ??
      locale
    );
  } catch {
    return locale;
  }
}
export const t = (key: string, options: Record<string, unknown> = {}): string =>
  String(i18n.t(key, options));
export default i18n;
