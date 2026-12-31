import { useId } from "react";
import { t } from "../i18n";
import { formatValue } from "../utils";
import type { Component, FieldDef, QueryResult, State } from "../types";

export function Chart({
  component,
  data,
  field,
  state,
}: {
  component: Component;
  data: QueryResult;
  field?: FieldDef;
  state: State;
}) {
  const titleId = useId();
  const spec = component.chart ?? { type: "bar", show_values: true };
  const groups =
    data.groups ??
    data.series?.map((d) => ({
      key: d.date,
      label: d.date,
      value: d.value,
      count: d.count,
    })) ??
    [];
  const value = (v: unknown) => formatValue(field, v, state.household);
  const label = (g: (typeof groups)[number]) =>
    g.key === "__other__"
      ? t("chart.other")
      : g.key === "__unseen__"
        ? t("field.unseen")
        : g.label || t("chart.empty_group");
  const numbers = groups.map((g) => Number(g.value ?? 0));
  const low = Math.min(0, ...numbers),
    high = Math.max(0, ...numbers);
  const y = (n: number) => 180 - ((n - low) / (high - low || 1)) * 150;
  const x = (i: number) => 35 + ((i + 0.5) * 530) / Math.max(1, groups.length);
  const points = numbers.map((n, i) => `${x(i)},${y(n)}`).join(" ");
  const target = Number(spec.target || 1),
    current = Number(data.value ?? 0);
  const total = numbers.reduce((sum, n) => sum + n, 0);
  const negativeDonut = spec.type === "donut" && numbers.some((n) => n < 0);
  let accumulated = 0;
  return (
    <div className="data-chart">
      {negativeDonut ? (
        <p role="status">{t("chart.negative_donut")}</p>
      ) : (
        <svg viewBox="0 0 600 230" role="img" aria-labelledby={titleId}>
          <title id={titleId}>{component.title}</title>
          {spec.type === "progress" ? (
            <>
              <rect
                x="30"
                y="85"
                width="540"
                height="30"
                rx="15"
                fill="var(--line)"
              />
              <rect
                x="30"
                y="85"
                width={Math.max(0, Math.min(1, current / target)) * 540}
                height="30"
                rx="15"
                fill="var(--accent)"
              />
              <text x="300" y="155" textAnchor="middle" fill="var(--ink)">
                {t("chart.progress_value", {
                  value: value(data.value),
                  target: value(spec.target),
                })}
              </text>
            </>
          ) : spec.type === "donut" ? (
            <>
              <circle
                cx="300"
                cy="105"
                r="75"
                fill="none"
                stroke="var(--line)"
                strokeWidth="32"
              />
              {groups.map((g, i) => {
                const fraction = total > 0 ? numbers[i] / total : 0;
                const offset = accumulated;
                accumulated += fraction;
                return (
                  <circle
                    key={g.key}
                    cx="300"
                    cy="105"
                    r="75"
                    pathLength="100"
                    fill="none"
                    stroke={`color-mix(in srgb, var(--accent) ${Math.max(25, 100 - (i % 8) * 10)}%, var(--panel))`}
                    strokeWidth="32"
                    strokeDasharray={`${fraction * 100} ${100 - fraction * 100}`}
                    strokeDashoffset={-offset * 100}
                    transform="rotate(-90 300 105)"
                  >
                    <title>
                      {t("chart.label_value", {
                        label: label(g),
                        value: value(g.value),
                      })}
                    </title>
                  </circle>
                );
              })}
              <text x="300" y="110" textAnchor="middle" fill="var(--ink)">
                {value(data.value)}
              </text>
            </>
          ) : (
            <>
              <line
                x1="30"
                x2="570"
                y1={y(0)}
                y2={y(0)}
                stroke="var(--muted)"
              />
              {spec.type === "area" && groups.length > 0 && (
                <polygon
                  points={`${x(0)},${y(0)} ${points} ${x(groups.length - 1)},${y(0)}`}
                  fill="var(--accent)"
                  opacity="0.2"
                />
              )}
              {(spec.type === "line" || spec.type === "area") && (
                <polyline
                  points={points}
                  fill="none"
                  stroke="var(--accent)"
                  strokeWidth="3"
                />
              )}
              {groups.map((g, i) => (
                <g key={g.key}>
                  {spec.type === "bar" ? (
                    <rect
                      x={x(i) - 200 / Math.max(1, groups.length)}
                      y={Math.min(y(numbers[i]), y(0))}
                      width={400 / Math.max(1, groups.length)}
                      height={Math.max(1, Math.abs(y(numbers[i]) - y(0)))}
                      fill="var(--accent)"
                    >
                      <title>
                        {t("chart.label_value", {
                          label: label(g),
                          value: value(g.value),
                        })}
                      </title>
                    </rect>
                  ) : (
                    <circle
                      cx={x(i)}
                      cy={y(numbers[i])}
                      r="3"
                      fill="var(--accent)"
                    >
                      <title>
                        {t("chart.label_value", {
                          label: label(g),
                          value: value(g.value),
                        })}
                      </title>
                    </circle>
                  )}
                  {groups.length <= 12 && (
                    <text
                      x={x(i)}
                      y="211"
                      textAnchor="middle"
                      fill="var(--muted)"
                      fontSize="10"
                    >
                      {label(g).slice(0, 12)}
                    </text>
                  )}
                  {spec.show_values !== false && groups.length <= 8 && (
                    <text
                      x={x(i)}
                      y={Math.max(15, y(numbers[i]) - 7)}
                      textAnchor="middle"
                      fill="var(--ink)"
                      fontSize="11"
                    >
                      {value(g.value)}
                    </text>
                  )}
                </g>
              ))}
            </>
          )}
        </svg>
      )}
      {spec.type === "donut" && !negativeDonut && (
        <ul className="chart-legend">
          {groups.map((g) => (
            <li key={g.key}>
              <span>{label(g)}</span>
              <b>{value(g.value)}</b>
            </li>
          ))}
        </ul>
      )}
      <div className={negativeDonut ? "" : "sr-only"}>
        <table>
          <caption>{component.title}</caption>
          <thead>
            <tr>
              <th>{t("chart.group")}</th>
              <th>{t("chart.value")}</th>
            </tr>
          </thead>
          <tbody>
            {spec.type === "progress" ? (
              <tr>
                <td>{t("chart.target")}</td>
                <td>
                  {t("chart.progress_value", {
                    value: value(data.value),
                    target: value(spec.target),
                  })}
                </td>
              </tr>
            ) : (
              groups.map((g) => (
                <tr key={g.key}>
                  <td>{label(g)}</td>
                  <td>{value(g.value)}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
