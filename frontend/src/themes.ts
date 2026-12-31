import { useEffect, useState } from "react";
import type { CSSProperties } from "react";
import { isTelegram, telegram } from "./telegram";
import type { TelegramTheme } from "./telegram";
export const accentNames = [
  "teal",
  "blue",
  "violet",
  "forest",
  "ocean",
  "sunset",
  "plum",
  "slate",
  "telegram",
] as const;
export type Accent = (typeof accentNames)[number];
export type Scheme = "light" | "dark";
export type ThemeScheme = Scheme | "auto";
export type Palette = Record<
  | "accent"
  | "accent-soft"
  | "hero"
  | "panel"
  | "bg"
  | "ink"
  | "muted"
  | "line"
  | "button-ink",
  string
>;
const colors: Record<Accent, [string, string, string, string]> = {
  teal: ["#006558", "#e2f2ec", "#a0dcc7", "#243e35"],
  blue: ["#225a92", "#e7f0fb", "#a8d0ff", "#233952"],
  violet: ["#684293", "#f0eafa", "#d7b9fa", "#3c2c51"],
  forest: ["#35621d", "#eaf2df", "#b7d99a", "#304020"],
  ocean: ["#075f72", "#e0f3f5", "#93d8e5", "#213e45"],
  sunset: ["#97401f", "#fbece1", "#ffbea0", "#503225"],
  plum: ["#81355f", "#f7e9f0", "#f0afd4", "#482d3e"],
  slate: ["#48576d", "#edf0f5", "#c1cedf", "#303b4a"],
  telegram: ["#075d96", "#e3f2fb", "#9bd4ff", "#243c50"],
};
export function contrast(foreground: string, background: string) {
  const luminance = (hex: string) => {
    const channels = hex
      .slice(1)
      .match(/.{2}/g)!
      .map((channel) => {
        const c = parseInt(channel, 16) / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
    return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
  };
  const a = luminance(foreground),
    b = luminance(background);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
export function paletteFor(
  name: string,
  scheme: Scheme,
  params: TelegramTheme = {},
): Palette {
  const colorset = colors[name as Accent] || colors.teal;
  const dark = scheme === "dark";
  const p: Palette = {
    accent: colorset[dark ? 2 : 0],
    "accent-soft": colorset[dark ? 3 : 1],
    hero: colorset[dark ? 3 : 1],
    panel: dark ? "#182622" : "#ffffff",
    bg: dark ? "#101c18" : "#f6f8f6",
    ink: dark ? "#e8f0ec" : "#243d36",
    muted: dark ? "#b2c3b9" : "#607369",
    line: dark ? "#42534a" : "#dbe3dc",
    "button-ink": dark ? "#10231c" : "#ffffff",
  };
  if (name === "telegram") {
    const hex = (value: string | undefined) =>
      value && /^#[0-9a-f]{6}$/i.test(value) ? value : undefined;
    const panel = hex(params.section_bg_color) || hex(params.bg_color);
    const ink = hex(params.text_color);
    const accent = hex(params.button_color);
    if (panel && ink && contrast(ink, panel) >= 4.5) {
      p.panel = panel;
      p.ink = ink;
      p.bg = hex(params.secondary_bg_color) || panel;
    }
    if (
      accent &&
      contrast(accent, p.panel) >= 4.5 &&
      contrast(accent, p["accent-soft"]) >= 4.5
    )
      p.accent = accent;
    // Telegram themes are user-supplied; retain readable fallbacks for unsafe pairs.
    if (contrast(p.accent, p.panel) < 4.5) p.accent = p.ink;
    if (contrast(p.accent, p["accent-soft"]) < 4.5) p["accent-soft"] = p.panel;
    p.hero = p["accent-soft"];
    if (contrast(p.muted, p.panel) < 4.5) p.muted = p.ink;
    p["button-ink"] =
      contrast("#ffffff", p.accent) >= 4.5 ? "#ffffff" : "#101c18";
  }
  return p;
}
export const paletteStyle = (palette: Palette) =>
  Object.fromEntries(
    Object.entries(palette).map(([key, value]) => [`--${key}`, value]),
  ) as CSSProperties;
export function useResolvedTheme(
  household: Record<string, unknown> | undefined,
  personal = "inherit",
) {
  const [device, setDevice] = useState<Scheme>(() =>
    window.matchMedia?.("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light",
  );
  const [telegramRevision, setTelegramRevision] = useState(0);
  useEffect(() => {
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    const update = () => setDevice(media?.matches ? "dark" : "light");
    const theme = () => setTelegramRevision((n) => n + 1);
    media?.addEventListener("change", update);
    telegram()?.onEvent("themeChanged", theme);
    return () => {
      media?.removeEventListener("change", update);
      telegram()?.offEvent("themeChanged", theme);
    };
  }, []);
  const choice =
    personal !== "inherit" ? personal : String(household?.scheme || "light");
  const scheme: Scheme =
    choice === "auto"
      ? isTelegram()
        ? telegram()!.colorScheme
        : device
      : choice === "dark"
        ? "dark"
        : "light";
  const palette = paletteFor(
    String(household?.accent || "teal"),
    scheme,
    telegram()?.themeParams,
  );
  useEffect(() => {
    const meta = document.querySelector('meta[name="theme-color"]');
    meta?.setAttribute("content", palette.panel);
    if (isTelegram()) {
      telegram()?.setHeaderColor?.(palette.panel);
      telegram()?.setBackgroundColor?.(palette.bg);
    }
  }, [palette.panel, palette.bg, telegramRevision]);
  return { scheme, palette, style: paletteStyle(palette) };
}
