import { describe, expect, it } from "vitest";
import { accentNames, contrast, paletteFor } from "./themes";
describe("accessible palettes", () => {
  for (const name of accentNames)
    for (const scheme of ["light", "dark"] as const)
      it(`${name} ${scheme} satisfies AA text contrast`, () => {
        const p = paletteFor(name, scheme);
        expect(contrast(p.accent, p.panel)).toBeGreaterThanOrEqual(4.5);
        expect(contrast(p.accent, p["accent-soft"])).toBeGreaterThanOrEqual(
          4.5,
        );
        expect(contrast(p.ink, p.panel)).toBeGreaterThanOrEqual(4.5);
        expect(contrast(p.muted, p.panel)).toBeGreaterThanOrEqual(4.5);
        expect(contrast(p["button-ink"], p.accent)).toBeGreaterThanOrEqual(4.5);
      });
  it("rejects unsafe SDK colors without losing readable controls", () => {
    const p = paletteFor("telegram", "light", {
      bg_color: "#000000",
      text_color: "#ffffff",
      button_color: "#000001",
      hint_color: "url(evil)",
    });
    expect(contrast(p.accent, p.panel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(p.accent, p["accent-soft"])).toBeGreaterThanOrEqual(4.5);
    expect(contrast(p.muted, p.panel)).toBeGreaterThanOrEqual(4.5);
  });
});
