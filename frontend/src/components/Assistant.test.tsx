import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Assistant } from "./Assistant";
import { state, type } from "../test/fixtures";
import { api } from "../api";
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  api: vi.fn(),
}));
vi.mock("./VoiceInput", () => ({ VoiceInput: () => null }));
it("reuses the same request key after transport failure and retains conversation while closed", async () => {
  const requests: unknown[] = [];
  let attempts = 0;
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/agent/history") return { items: [] };
    requests.push(data);
    if (attempts++ === 0) throw new TypeError("Failed to fetch");
    return { message: "Applied once", change: null };
  });
  const props = {
    state,
    open: true,
    onStatus: vi.fn(),
    close: vi.fn(),
    onChanged: vi.fn().mockResolvedValue(undefined),
    onError: vi.fn(),
    currentPageKey: "reading",
  };
  const { rerender } = render(<Assistant {...props} />);
  fireEvent.change(screen.getByLabelText("Message your assistant"), {
    target: { value: "Add a book" },
  });
  fireEvent.click(screen.getByLabelText("Send message"));
  await waitFor(() => expect(props.onError).toHaveBeenCalled());
  rerender(<Assistant {...props} open={false} />);
  rerender(<Assistant {...props} currentPageKey="shopping" />);
  expect(screen.getByLabelText("Message your assistant")).toHaveValue(
    "Add a book",
  );
  fireEvent.click(screen.getByLabelText("Send message"));
  await screen.findByText("Applied once");
  expect(requests[0]).toEqual(requests[1]);
  expect(requests[0]).toMatchObject({ current_page_key: "reading" });
  expect(props.onChanged).toHaveBeenCalledTimes(1);
});
it("ignores a late reply after the private context unmounts", async () => {
  let finish: (value: unknown) => void = () => {};
  vi.mocked(api).mockImplementation((path) =>
    path === "/agent/history"
      ? Promise.resolve({ items: [] })
      : new Promise((resolve) => {
          finish = resolve;
        }),
  );
  const changed = vi.fn();
  const { unmount } = render(
    <Assistant
      state={state}
      open
      onStatus={vi.fn()}
      close={vi.fn()}
      onChanged={changed}
      onError={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("Message your assistant"), {
    target: { value: "Read books" },
  });
  fireEvent.click(screen.getByLabelText("Send message"));
  unmount();
  finish({ message: "Private reply", change: null });
  await Promise.resolve();
  expect(changed).not.toHaveBeenCalled();
});

it("suggests the household's own collections, never a fixed subject", async () => {
  vi.mocked(api).mockResolvedValue({ items: [] });
  const props = {
    open: true,
    onStatus: vi.fn(),
    close: vi.fn(),
    onChanged: vi.fn().mockResolvedValue(undefined),
    onError: vi.fn(),
  };
  const { rerender } = render(<Assistant {...props} state={state} />);
  await waitFor(() => expect(api).toHaveBeenCalled());
  expect(screen.queryByText(/How many entries/)).toBeNull();
  rerender(<Assistant {...props} state={{ ...state, resources: [type] }} />);
  expect(screen.getByText("How many entries are in Books?")).toBeVisible();
});

const chat = {
  state,
  open: true,
  onStatus: vi.fn(),
  close: vi.fn(),
  onChanged: vi.fn().mockResolvedValue(undefined),
  onError: vi.fn(),
};
const say = (text: string) => {
  fireEvent.change(screen.getByLabelText("Message your assistant"), {
    target: { value: text },
  });
  fireEvent.click(screen.getByLabelText("Send message"));
};

it("sends the next message as the answer to the assistant's question", async () => {
  const sent: Record<string, unknown>[] = [];
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/agent/history") return { items: [] };
    sent.push(data as Record<string, unknown>);
    return sent.length === 1
      ? {
          message: "What should it keep?",
          change: null,
          question: { id: "q1" },
        }
      : { message: "Created", change: null };
  });
  render(<Assistant {...chat} />);
  say("Create a list");
  expect(
    await screen.findByText("You are answering: What should it keep?"),
  ).toBeVisible();
  expect(screen.queryByText("No changes were made.")).toBeNull();
  say("Our bikes");
  await screen.findByText("Created");
  expect(sent[0]).not.toHaveProperty("answers");
  expect(sent[1]).toMatchObject({ message: "Our bikes", answers: "q1" });
  expect(screen.queryByText(/You are answering/)).toBeNull();
});

it("brings an open question back and lets the person set it aside", async () => {
  const sent: Record<string, unknown>[] = [];
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/agent/history")
      return {
        items: [
          {
            key: "turn-1",
            message: "How often?",
            created_at: "2026-01-01T10:00:00Z",
            change: null,
            question: { id: "q2" },
            provider: "local",
            model: "m",
          },
        ],
      };
    sent.push(data as Record<string, unknown>);
    return { message: "Three books", change: null };
  });
  render(<Assistant {...chat} />);
  expect(
    await screen.findByText("You are answering: How often?"),
  ).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Ask something else" }));
  say("How many books?");
  await screen.findByText("Three books");
  expect(sent[0]).not.toHaveProperty("answers");
});
