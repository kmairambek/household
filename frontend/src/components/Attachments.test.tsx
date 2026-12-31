import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { Attachments } from "./Attachments";
import { api } from "../api";
import { state } from "../test/fixtures";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
it("keeps the same upload key after uncertain failure and sends raw file metadata", async () => {
  let attempts = 0;
  vi.mocked(api).mockImplementation(async (_path, data) => {
    if (data === undefined)
      return { enabled: true, max_bytes: 5242880, items: [] };
    if (attempts++ === 0) throw new TypeError("Failed to fetch");
    return { attachment: { key: "a" }, change: { version: 2 } };
  });
  const changed = vi.fn().mockResolvedValue(undefined);
  render(<Attachments recordKey="r_one" state={state} onChanged={changed} />);
  const input = await screen.findByLabelText("Upload a file");
  const file = new File(["safe"], "note.txt", { type: "text/plain" });
  fireEvent.change(input, { target: { files: [file] } });
  fireEvent.click(await screen.findByRole("button", { name: "Retry upload" }));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  const requests = vi
    .mocked(api)
    .mock.calls.filter((call) => call[1] !== undefined);
  expect(requests).toHaveLength(2);
  expect(requests[0][1]).toBe(file);
  expect(requests[0][3]).toEqual(requests[1][3]);
  expect(requests[0][3]?.["X-File-Name"]).toBe("note.txt");
});
it("does not refresh or show a late upload result after changing records", async () => {
  let finish: (value: unknown) => void = () => {};
  vi.mocked(api).mockImplementation((_path, data) =>
    data === undefined
      ? Promise.resolve({ enabled: true, max_bytes: 5242880, items: [] })
      : new Promise((resolve) => {
          finish = resolve;
        }),
  );
  const changed = vi.fn();
  const { rerender } = render(
    <Attachments
      key="r_one"
      recordKey="r_one"
      state={state}
      onChanged={changed}
    />,
  );
  const input = await screen.findByLabelText("Upload a file");
  fireEvent.change(input, {
    target: { files: [new File(["safe"], "note.txt", { type: "text/plain" })] },
  });
  rerender(
    <Attachments
      key="r_two"
      recordKey="r_two"
      state={state}
      onChanged={changed}
    />,
  );
  finish({ attachment: { key: "private" }, change: { version: 2 } });
  await Promise.resolve();
  expect(changed).not.toHaveBeenCalled();
});
