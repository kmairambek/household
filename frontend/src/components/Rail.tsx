import { useRef } from "react";
import type { ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { t } from "../i18n";

export function Rail({
  children,
  label,
}: {
  children: ReactNode;
  label: string;
}) {
  const rail = useRef<HTMLDivElement>(null);
  const move = (direction: number) => {
    const el = rail.current;
    if (el)
      el.scrollBy({
        left: direction * el.clientWidth,
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "auto"
          : "smooth",
      });
  };
  return (
    <section className="component-rail full" aria-label={label}>
      <div className="rail-controls">
        <button
          className="icon-button"
          onClick={() => move(-1)}
          aria-label={t("chart.previous_block")}
        >
          <ChevronLeft size={18} />
        </button>
        <button
          className="icon-button"
          onClick={() => move(1)}
          aria-label={t("chart.next_block")}
        >
          <ChevronRight size={18} />
        </button>
      </div>
      <div className="rail-track" ref={rail} tabIndex={0}>
        {children}
      </div>
    </section>
  );
}
