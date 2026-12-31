import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { PageEditor } from "./PageEditor";
import { api } from "../api";
import { applyLocale } from "../i18n";
import { state, type } from "../test/fixtures";
import type { PageDef, Resource } from "../types";
vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  api: vi.fn(),
}));
beforeEach(() => {
  applyLocale("en");
  vi.mocked(api)
    .mockReset()
    .mockResolvedValue({ rows: [], total: 0, value: 0, truncated: false });
});
const modelOffState = {
  ...state,
  resources: [type],
  agent: { ...state.agent, enabled: false },
};
it("previews through the authorised query API and saves queries plus page in one versioned change without AI", async () => {
  const saved = vi.fn().mockResolvedValue(undefined);
  render(
    <PageEditor
      pageKey="home"
      state={modelOffState}
      onSaved={saved}
      onClose={vi.fn()}
      onAsk={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Add block" }));
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith(
      "/query",
      expect.objectContaining({ type_key: "books", aggregate: "count" }),
      expect.any(AbortSignal),
    ),
  );
  fireEvent.change(screen.getByLabelText("Page title"), {
    target: { value: "Reading" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save page" }));
  await waitFor(() => expect(saved).toHaveBeenCalledOnce());
  const call = vi.mocked(api).mock.calls.find(([path]) => path === "/changes")!;
  expect(call[1]).toMatchObject({
    expected_version: 1,
    operations: [
      { op: "query.save", definition: { type_key: "books" } },
      { op: "ui.put_page", key: "home", definition: { title: "Reading" } },
    ],
  });
  expect(
    vi.mocked(api).mock.calls.some(([path]) => path.includes("agent")),
  ).toBe(false);
});
it("keeps the original version and idempotency key on an uncertain retry", async () => {
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/changes") throw new TypeError("Failed to fetch");
    return { rows: [], total: 0, value: 0, truncated: false };
  });
  const props = {
    pageKey: "home",
    state: modelOffState,
    onSaved: vi.fn(),
    onClose: vi.fn(),
    onAsk: vi.fn(),
  };
  const { rerender } = render(<PageEditor {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Add block" }));
  fireEvent.click(screen.getByRole("button", { name: "Save page" }));
  await screen.findByRole("alert");
  rerender(
    <PageEditor
      {...props}
      state={{
        ...modelOffState,
        household: { ...modelOffState.household, version: 2 },
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Save page" }));
  await waitFor(() =>
    expect(
      vi.mocked(api).mock.calls.filter(([p]) => p === "/changes"),
    ).toHaveLength(2),
  );
  const calls = vi.mocked(api).mock.calls.filter(([p]) => p === "/changes");
  expect(calls[0][1]).toEqual(calls[1][1]);
});
it("rejects a solitary swipe rail before saving", async () => {
  render(
    <PageEditor
      pageKey="home"
      state={modelOffState}
      onSaved={vi.fn()}
      onClose={vi.fn()}
      onAsk={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Add block" }));
  fireEvent.change(screen.getByLabelText(/Swipe strip name/), {
    target: { value: "solo" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save page" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("at least two");
  expect(vi.mocked(api).mock.calls.some(([p]) => p === "/changes")).toBe(false);
});
it("warns about a newer version of this page, not about changes elsewhere", () => {
  const block = {
    key: "all",
    kind: "metric",
    title: "All",
    type_key: null,
    query_key: "q_all",
    fields: [],
    text: "",
    span: "full",
  };
  const resources = (page: number, query: number, other: number) => [
    { ...type, version: other },
    {
      kind: "query",
      key: "q_all",
      owner_id: 1,
      version: query,
      body: { type_key: "books", aggregate: "count" },
    },
    {
      kind: "page",
      key: "home",
      owner_id: 1,
      version: page,
      body: { title: "Home", components: [block] },
    },
  ];
  const at = (version: number, items: ReturnType<typeof resources>) => ({
    ...modelOffState,
    household: { ...modelOffState.household, version },
    resources: items,
  });
  const props = {
    pageKey: "home",
    page: resources(2, 2, 3)[2] as unknown as Resource<PageDef>,
    onSaved: vi.fn(),
    onClose: vi.fn(),
    onAsk: vi.fn(),
  };
  const { rerender } = render(
    <PageEditor {...props} state={at(3, resources(2, 2, 3))} />,
  );
  const warning = /saved a newer version of this page/;
  expect(screen.queryByText(warning)).toBeNull();
  rerender(<PageEditor {...props} state={at(7, resources(2, 2, 7))} />);
  expect(screen.queryByText(warning)).toBeNull();
  rerender(<PageEditor {...props} state={at(8, resources(2, 8, 7))} />);
  expect(screen.getByText(warning)).toBeInTheDocument();
  rerender(<PageEditor {...props} state={at(8, resources(8, 2, 7))} />);
  expect(screen.getByText(warning)).toBeInTheDocument();
});
