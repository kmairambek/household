import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { state } from "../test/fixtures";
import { useEntries } from "./useEntries";

const api = vi.hoisted(() => vi.fn());
vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  api,
}));

const TOTAL = 5;
const query = JSON.stringify({ type_key: "books", limit: 2 });
let stored: string[];

beforeEach(() => {
  stored = Array.from({ length: TOTAL }, (_, n) => `b${n}`);
  api.mockReset();
  api.mockImplementation(async (_path, body) => {
    const from = body.offset ?? 0;
    const rows = stored.slice(from, from + body.limit);
    return {
      rows: rows.map((key) => ({ key })),
      total: stored.length,
      truncated: stored.length > from + body.limit,
      value: null,
    };
  });
});

const keys = (result: { current: ReturnType<typeof useEntries> }) =>
  result.current.data?.rows.map((row) => row.key);

it("adds the next entries to those on the screen until all are there", async () => {
  const { result } = renderHook(() => useEntries(query, state, true));
  await waitFor(() => expect(keys(result)).toEqual(["b0", "b1"]));
  await act(() => result.current.more());
  expect(keys(result)).toEqual(["b0", "b1", "b2", "b3"]);
  expect(result.current.data?.truncated).toBe(true);
  await act(() => result.current.more());
  expect(keys(result)).toEqual(stored);
  expect(result.current.data?.truncated).toBe(false);
  expect(api.mock.calls.map(([, body]) => body.offset)).toEqual([
    undefined,
    2,
    4,
  ]);
});

it("keeps the opened pages when the household changes, and starts again for another query", async () => {
  const { result, rerender } = renderHook(
    ({ text, home }) => useEntries(text, home, true),
    { initialProps: { text: query, home: state } },
  );
  await waitFor(() => expect(keys(result)).toHaveLength(2));
  await act(() => result.current.more());
  stored = ["new", ...stored];
  rerender({ text: query, home: { ...state } });
  await waitFor(() => expect(keys(result)).toEqual(["new", "b0", "b1", "b2"]));
  rerender({
    text: JSON.stringify({ type_key: "books", limit: 2, descending: true }),
    home: state,
  });
  await waitFor(() => expect(keys(result)).toHaveLength(2));
});

it("shows an entry once when another one was added in between", async () => {
  const { result } = renderHook(() => useEntries(query, state, true));
  await waitFor(() => expect(keys(result)).toHaveLength(2));
  stored = ["new", ...stored];
  await act(() => result.current.more());
  expect(keys(result)).toEqual(["b0", "b1", "b2"]);
});

it("keeps what is shown when the next entries cannot be loaded", async () => {
  const { result } = renderHook(() => useEntries(query, state, true));
  await waitFor(() => expect(keys(result)).toHaveLength(2));
  api.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await act(() => result.current.more());
  expect(result.current.error).not.toBe("");
  expect(keys(result)).toEqual(["b0", "b1"]);
  await act(() => result.current.more());
  expect(keys(result)).toHaveLength(4);
});
