import {
  render,
  screen,
  fireEvent,
  waitFor,
  act,
} from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import App from "./App";
import { api } from "./api";
import { state, type } from "./test/fixtures";
vi.mock("./api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
vi.mock("./components/Assistant", () => ({ Assistant: () => null }));
const page = {
  key: "reading",
  kind: "page",
  owner_id: 1,
  body: {
    title: "Reading room",
    description: "Shared books",
    order: 1,
    components: [
      {
        key: "intro",
        kind: "text",
        title: "Welcome to reading",
        text: "Your books live here",
        type_key: null,
        query_key: null,
        fields: [],
        span: "full",
      },
    ],
  },
};
const record = {
  key: "r_book",
  kind: "record",
  owner_id: 1,
  body: {
    type_key: "books",
    data: { title: "The Hobbit" },
    visibility: "household",
  },
};
beforeEach(() => {
  window.history.replaceState({}, "", "/h/h-one/space/reading");
  vi.stubGlobal("scrollTo", vi.fn());
  vi.mocked(api).mockImplementation(async (path) => {
    if (path === "/auth/session")
      return { authenticated: true, registration_enabled: true };
    if (path === "/account")
      return {
        user: { id: 1, username: "test", name: "Test" },
        active_household_id: "h-one",
        households: [
          { id: "h-one", name: "Test home", role: "owner", member_id: 1 },
        ],
      };
    if (path === "/state")
      return {
        ...state,
        resources: [
          {
            ...type,
            key: "renewals",
            body: { ...type.body, label: "Renewal", plural: "Renewals" },
          },
          type,
          page,
        ],
      };
    if (path === "/records/r_book") return { record };
    if (path.endsWith("/attachments"))
      return { enabled: false, max_bytes: 5242880, items: [] };
    if (path === "/query")
      return { rows: [record], total: 1, truncated: false, value: null };
    return { items: [] };
  });
});
it("keeps onboarding mounted when polling sees a template before its theme is saved", async () => {
  window.history.replaceState({}, "", "/h/h-one/home");
  const fallback = vi.mocked(api).getMockImplementation()!;
  let installed = false;
  let finishTheme!: (value: unknown) => void;
  vi.mocked(api).mockImplementation(async (path, ...args) => {
    if (path === "/state")
      return {
        ...state,
        household: { ...state.household, version: installed ? 1 : 0 },
        resources: installed ? [type, page] : [],
      };
    if (path === "/templates")
      return {
        items: [
          {
            key: "reading",
            label: "Reading room",
            description: "Books",
            icon: "files",
            tags: [],
            applied: installed,
            type_keys: ["books"],
            page_keys: ["reading"],
          },
        ],
      };
    if (path === "/templates/apply") {
      installed = true;
      return {
        applied_keys: ["reading"],
        type_keys: ["books"],
        page_keys: ["reading"],
        changes: [],
        version: 1,
      };
    }
    if (path === "/changes")
      return new Promise((resolve) => {
        finishTheme = resolve;
      });
    return fallback(path, ...args);
  });
  render(<App />);
  fireEvent.click(
    await screen.findByRole("checkbox", { name: "Reading room" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Add selected spaces" }));
  await waitFor(() => expect(finishTheme).toBeDefined());
  await act(async () => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() =>
    expect(
      screen.getByRole("checkbox", { name: "Reading room" }),
    ).toBeChecked(),
  );
  expect(
    screen.getByRole("button", { name: "Adding your spaces…" }),
  ).toBeDisabled();
  await act(async () => {
    finishTheme({ version: 2 });
  });
  await screen.findByRole("heading", { level: 1, name: "Reading room" });
  expect(window.location.pathname).toBe("/h/h-one/space/reading");
});
it("opens a space from a fresh URL and restores it with browser back", async () => {
  render(<App />);
  await screen.findByRole("heading", { level: 1, name: "Reading room" });
  fireEvent.click(screen.getByRole("button", { name: /^More$/ }));
  fireEvent.click(screen.getByRole("button", { name: "Activity" }));
  await screen.findByRole("heading", { level: 1, name: "Activity" });
  expect(window.location.pathname).toBe("/h/h-one/activity");
  act(() => window.history.go(-2));
  await screen.findByRole("heading", { level: 1, name: "Reading room" });
  expect(window.location.pathname).toBe("/h/h-one/space/reading");
});
it("loads a record deep link after refresh and closes it to a valid route", async () => {
  window.history.replaceState({}, "", "/h/h-one/record/r_book");
  render(<App />);
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Edit book");
  expect(screen.getByDisplayValue("The Hobbit")).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Close editor"));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(window.location.pathname).toBe("/h/h-one/data");
  expect(screen.getByRole("button", { name: /^Books/ })).toHaveClass("active");
});
it("goes back to the page an entry was opened from", async () => {
  const fallback = vi.mocked(api).getMockImplementation()!;
  const listing = {
    ...page,
    body: {
      ...page.body,
      components: [
        {
          ...page.body.components[0],
          kind: "table",
          text: "",
          type_key: "books",
        },
      ],
    },
  };
  vi.mocked(api).mockImplementation(async (path, ...args) =>
    path === "/state"
      ? { ...state, resources: [type, listing] }
      : fallback(path, ...args),
  );
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Edit The Hobbit" }),
  );
  await screen.findByRole("dialog");
  expect(window.location.pathname).toBe("/h/h-one/record/r_book");
  fireEvent.click(screen.getByLabelText("Close editor"));
  await screen.findByRole("heading", { level: 1, name: "Reading room" });
  expect(window.location.pathname).toBe("/h/h-one/space/reading");
});
it("keeps edits entered immediately after opening a row while the deep-link read completes", async () => {
  window.history.replaceState({}, "", "/h/h-one/data");
  const previous = vi.mocked(api).getMockImplementation()!;
  let finish!: (value: unknown) => void;
  vi.mocked(api).mockImplementation((...args) =>
    args[0] === "/records/r_book"
      ? new Promise((resolve) => {
          finish = resolve;
        })
      : previous(...args),
  );
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /^Books/ }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Edit The Hobbit" }),
  );
  await screen.findByRole("dialog");
  fireEvent.change(screen.getByRole("textbox", { name: "Title" }), {
    target: { value: "The Hobbit edited immediately" },
  });
  await act(async () => finish({ record }));
  expect(screen.getByRole("textbox", { name: "Title" })).toHaveValue(
    "The Hobbit edited immediately",
  );
  act(() => window.history.back());
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});
it("shows a page the way this person arranged it and filters only for them", async () => {
  const fallback = vi.mocked(api).getMockImplementation()!;
  const shelf = {
    ...page.body.components[0],
    key: "shelf",
    kind: "table",
    title: "Shelf",
    type_key: "books",
  };
  const where = [{ field: "rating", op: "gt", value: 3 }];
  vi.mocked(api).mockImplementation(async (path, ...args) =>
    path === "/state"
      ? {
          ...state,
          member: { ...state.member, role: "viewer" },
          resources: [
            type,
            {
              ...page,
              body: {
                ...page.body,
                components: [...page.body.components, shelf],
              },
            },
            {
              kind: "view",
              key: "v1",
              owner_id: 1,
              body: {
                page_key: "reading",
                components: [
                  { key: "shelf", hidden: false, where },
                  { key: "intro", hidden: true, where: [] },
                ],
              },
            },
          ],
        }
      : fallback(path, ...args),
  );
  render(<App />);
  await screen.findByRole("heading", { name: "Shelf" });
  expect(screen.queryByText("Your books live here")).toBeNull();
  expect(screen.getByText("Your filter")).toBeInTheDocument();
  expect(screen.getByText(/Hidden blocks: 1/)).toBeInTheDocument();
  await waitFor(() =>
    expect(api).toHaveBeenCalledWith(
      "/query",
      expect.objectContaining({ type_key: "books", where }),
    ),
  );
  fireEvent.click(screen.getByRole("button", { name: "My view" }));
  expect(
    screen.getByRole("button", { name: "Show Welcome to reading" }),
  ).toBeInTheDocument();
});
