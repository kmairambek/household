import { useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";
import { t } from "../i18n";
import { api, APIError, newKey } from "../api";
import { errorText } from "../utils";
import { ThemeSwatches } from "./ThemeSwatches";
import { PageIcon } from "../icons";
import {
  ExportTemplate,
  ImportTemplate,
  type Applied as Added,
} from "./TemplateFiles";
import type { State } from "../types";
export type HouseholdTemplate = {
  key: string;
  icon: string;
  tags: string[];
  label: string;
  description: string;
  applied: boolean;
};
type Applied = Added & { applied_keys?: string[] };
export function TemplateGallery({
  state,
  onApplied,
  onEmpty,
  onApplying,
  onboarding = false,
}: {
  state: State;
  onApplied: (result: Applied) => Promise<void>;
  onEmpty?: () => void;
  onApplying?: (busy: boolean) => void;
  onboarding?: boolean;
}) {
  const [items, setItems] = useState<HouseholdTemplate[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  const [samples, setSamples] = useState(false);
  const [accent, setAccent] = useState("teal");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const mounted = useRef(false);
  const pending = useRef<{
    fingerprint: string;
    request: Record<string, unknown>;
    themeKey: string;
    applied?: Applied;
  } | null>(null);
  const canApply =
    ["owner", "adult"].includes(state.member.role) &&
    navigator.onLine !== false;
  useEffect(() => () => onApplying?.(false), [onApplying]);
  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    setLoading(true);
    void api<{ items: HouseholdTemplate[] }>(
      "/templates",
      undefined,
      controller.signal,
    )
      .then((result) => {
        if (!controller.signal.aborted) setItems(result.items);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => {
      mounted.current = false;
      controller.abort();
    };
  }, [state.household.id, state.household.version]);
  const apply = async () => {
    const fingerprint = JSON.stringify({ selected, names, samples, accent });
    if (pending.current?.fingerprint !== fingerprint)
      pending.current = {
        fingerprint,
        request: {
          keys: selected,
          names: Object.fromEntries(
            selected
              .map((key) => [key, (names[key] || "").trim()])
              .filter(([, name]) => name),
          ),
          expected_version: state.household.version,
          idempotency_key: newKey(),
          with_samples: samples,
        },
        themeKey: newKey(),
      };
    const request = pending.current;
    setBusy(true);
    onApplying?.(true);
    setError("");
    try {
      request.applied ??= await api<Applied>(
        "/templates/apply",
        request.request,
      );
      if (!mounted.current) return;
      if (onboarding)
        await api("/changes", {
          protocol: "household.v1",
          expected_version: request.applied.version,
          idempotency_key: request.themeKey,
          summary: t("themes.updated"),
          operations: [
            {
              op: "ui.set_theme",
              scheme: "auto",
              accent,
              density: "comfortable",
            },
          ],
        });
      if (!mounted.current) return;
      pending.current = null;
      await onApplied(request.applied);
      if (mounted.current) {
        setSelected([]);
        setNames({});
      }
    } catch (e) {
      if (mounted.current) {
        if (
          e instanceof APIError &&
          e.status > 0 &&
          e.status < 500 &&
          !request.applied
        )
          pending.current = null;
        setError(errorText(e));
      }
    } finally {
      if (mounted.current) setBusy(false);
      onApplying?.(false);
    }
  };
  return (
    <section className="template-gallery" aria-labelledby="gallery-title">
      <div className="section-heading">
        <div>
          <h2 id="gallery-title">{t("templates.choose")}</h2>
          <p>{t("templates.detail")}</p>
        </div>
        <PageIcon name="list" size={25} />
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {loading && <p role="status">{t("data.loading")}</p>}
      <div className="template-grid">
        {items.map((item) => {
          return (
            <label
              className={`template-card ${selected.includes(item.key) ? "chosen" : ""} ${item.applied ? "applied" : ""}`}
              key={item.key}
            >
              <input
                type="checkbox"
                aria-label={item.label}
                checked={selected.includes(item.key)}
                disabled={busy || !canApply}
                onChange={(event) =>
                  setSelected((current) =>
                    event.target.checked
                      ? [...current, item.key]
                      : current.filter((key) => key !== item.key),
                  )
                }
              />
              <span className="icon-box">
                <PageIcon name={item.icon} size={22} />
              </span>
              <strong>{item.label}</strong>
              <p>{item.description}</p>
              {item.applied && (
                <span className="template-applied">
                  <Check size={14} />
                  {t("templates.added")}
                </span>
              )}
            </label>
          );
        })}
      </div>
      {canApply && (
        <>
          {items
            .filter((item) => item.applied && selected.includes(item.key))
            .map((item) => (
              <label className="field" key={item.key}>
                {t("templates.copy_name", { name: item.label })}
                <input
                  value={names[item.key] || ""}
                  maxLength={60}
                  disabled={busy}
                  placeholder={t("template_file.name_example")}
                  onChange={(event) =>
                    setNames((now) => ({
                      ...now,
                      [item.key]: event.target.value,
                    }))
                  }
                />
              </label>
            ))}
          <label className="check-field">
            <input
              type="checkbox"
              checked={samples}
              onChange={(event) => setSamples(event.target.checked)}
              disabled={busy}
            />
            {t("templates.samples")}
          </label>
          {onboarding && (
            <ThemeSwatches
              value={accent}
              onChange={setAccent}
              disabled={busy}
            />
          )}
          <div className="gallery-actions">
            <button
              className="button primary"
              disabled={busy || !selected.length}
              onClick={() => void apply()}
            >
              {busy ? t("templates.adding") : t("templates.apply")}
            </button>
            {onEmpty && (
              <button className="button text" disabled={busy} onClick={onEmpty}>
                {t("templates.start_empty")}
              </button>
            )}
          </div>
        </>
      )}
      <p className="panel-footnote">{t("templates.undo_note")}</p>
      {canApply && (
        <div className="template-files">
          <ImportTemplate state={state} onApplied={onApplied} />
          {!onboarding && <ExportTemplate state={state} />}
        </div>
      )}
    </section>
  );
}
