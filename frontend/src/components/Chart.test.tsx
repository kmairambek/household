import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Chart } from "./Chart";
import { state } from "../test/fixtures";
import { applyLocale } from "../i18n";
import type { Component } from "../types";
const component: Component = {
  key: "expenses",
  kind: "chart",
  title: "Expenses",
  query_key: "q",
  type_key: null,
  fields: [],
  text: "",
  span: "full",
};
const data = {
  rows: [],
  value: "10",
  total: 2,
  truncated: false,
  groups: [
    { key: "food", label: "Food", value: "20", count: 1 },
    { key: "refund", label: "Refund", value: "-10", count: 1 },
  ],
};
it.each(["bar", "line", "area", "donut", "progress"] as const)(
  "renders %s with an accessible complete table",
  (mark) => {
    applyLocale("en");
    render(
      <Chart
        component={{
          ...component,
          chart: {
            type: mark,
            ...(mark === "progress" ? { target: 100 } : {}),
          },
        }}
        data={data}
        state={state}
      />,
    );
    expect(screen.getByRole("table")).toBeInTheDocument();
    if (mark === "donut")
      expect(screen.getByRole("status")).toHaveTextContent("negative");
    else
      expect(screen.getByRole("img", { name: "Expenses" })).toBeInTheDocument();
  },
);
