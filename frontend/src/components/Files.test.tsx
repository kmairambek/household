import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api, APIError } from "../api";
import { uploadFile } from "../files";
import { state as plain, type as books } from "../test/fixtures";
import type { FieldDef, FileItem, RecordItem, State } from "../types";
import { Attachments } from "./Attachments";
import { Block, RecordForm } from "./Data";
import { FileSpace } from "./FileSpace";

vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
vi.mock("../files", async (original) => ({
  ...(await original<object>()),
  uploadFile: vi.fn(),
}));

const state: State = {
  ...plain,
  files: { enabled: true, max_bytes: 1000 },
};
const item = (key: string, kind: FileItem["kind"] = "image"): FileItem => ({
  key,
  kind,
  filename: `${key}.x`,
  mime_type: "",
  size: 10,
  created_at: "2026-01-01T00:00:00Z",
  scanned: true,
});
const field: FieldDef = {
  key: "photos",
  label: "Photos",
  kind: "file",
  accept: ["image", "video"],
  required: false,
  options: [],
  read: "household",
  sealed: false,
};
const type = {
  ...books,
  body: { ...books.body, fields: [books.body.fields[0], field] },
};
const entry = (key: string, files: FileItem[]): RecordItem => ({
  key,
  kind: "record",
  owner_id: 1,
  body: {
    type_key: "books",
    visibility: "household",
    data: { title: key, photos: files.map((file) => file.key) },
  },
  files: { photos: files },
});
const choose = (label: string, ...names: string[]) =>
  fireEvent.change(screen.getByLabelText(label), {
    target: { files: names.map((name) => new File(["x"], name)) },
  });
beforeEach(() => {
  vi.mocked(api).mockReset().mockResolvedValue({ items: [] });
  vi.mocked(uploadFile).mockReset();
});

it("saves an entry with the files that were added and without those removed", async () => {
  vi.mocked(uploadFile).mockImplementation(async (file) => ({
    id: "u",
    file: item(`file_${file.name}`),
  }));
  const save = vi.fn().mockResolvedValue(undefined);
  render(
    <RecordForm
      type={type}
      record={entry("trip", [item("file_old"), item("file_kept")])}
      state={state}
      onSave={save}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Remove file_old.x" }));
  choose("Add files to Photos", "one", "two");
  await screen.findByText("file_two.x");
  fireEvent.click(await screen.findByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(save).toHaveBeenCalled());
  expect(save.mock.calls[0][0][0].data.photos).toEqual([
    "file_kept",
    "file_one",
    "file_two",
  ]);
});

it("waits with saving while a file is on its way", async () => {
  let arrive: (value: unknown) => void = () => {};
  vi.mocked(uploadFile).mockReturnValue(
    new Promise((resolve) => (arrive = resolve as typeof arrive)),
  );
  render(<RecordForm type={type} state={state} onSave={vi.fn()} />);
  choose("Add files to Photos", "one");
  expect(
    await screen.findByRole("button", { name: /Files are still being added/ }),
  ).toBeDisabled();
  arrive({ id: "u", file: item("file_one") });
  expect(await screen.findByRole("button", { name: /Add book/ })).toBeEnabled();
});

it("continues a failed upload under the same name, and drops a refused one", async () => {
  vi.mocked(uploadFile)
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockRejectedValueOnce(new APIError("", 422, "file_type"))
    .mockResolvedValueOnce({ id: "u", file: item("file_one") });
  render(<RecordForm type={type} state={state} onSave={vi.fn()} />);
  choose("Add files to Photos", "one", "two");
  expect(await screen.findAllByRole("alert")).toHaveLength(2);
  // A file of the wrong kind stays wrong, so only the other can go on.
  expect(screen.queryByRole("button", { name: "Try two again" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Try one again" }));
  await screen.findByText("file_one.x");
  const calls = vi.mocked(uploadFile).mock.calls;
  expect(calls[2][1].id).toBe(calls[0][1].id);
  fireEvent.click(screen.getByRole("button", { name: "Cancel two" }));
  expect(screen.queryByRole("alert")).toBeNull();
});

it("refuses a file that is too large before sending it", async () => {
  render(<RecordForm type={type} state={state} onSave={vi.fn()} />);
  fireEvent.change(screen.getByLabelText("Add files to Photos"), {
    target: { files: [new File(["x".repeat(1001)], "big")] },
  });
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(uploadFile).not.toHaveBeenCalled();
});

it("walks through all pictures of a gallery and goes to the entry", async () => {
  const rows = [
    entry("one", [item("file_a"), item("file_b", "video")]),
    entry("two", []),
    entry("three", [item("file_c")]),
  ];
  const edit = vi.fn();
  render(
    <Block
      component={{
        key: "album",
        kind: "gallery",
        title: "Album",
        type_key: "books",
        query_key: null,
        fields: [],
        text: "",
        span: "full",
      }}
      state={{ ...state, resources: [type] }}
      preview
      previewData={{ rows, total: 3, truncated: false, value: null }}
      onEdit={edit}
      onSaved={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /two/ }));
  expect(edit).toHaveBeenCalledWith(type, rows[1]);
  fireEvent.click(screen.getByRole("button", { name: /one/ }));
  const viewer = screen.getByRole("dialog", { name: "one" });
  expect(viewer.querySelector("img")?.getAttribute("src")).toBe(
    "/api/files/file_a/view",
  );
  fireEvent.keyDown(window, { key: "ArrowRight" });
  // A recording this browser cannot play still offers its download.
  fireEvent.error(viewer.querySelector("video")!);
  expect(screen.getByRole("alert")).toHaveTextContent(
    "This cannot be shown here.",
  );
  expect(
    screen.getByRole("link", { name: "Download file_b.x" }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(screen.getByText("3 of 3")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Open the entry" }));
  expect(edit).toHaveBeenLastCalledWith(type, rows[2]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("closes only the viewer with Escape, not the form behind it", () => {
  const behind = vi.fn();
  document.addEventListener("keydown", behind);
  render(
    <RecordForm
      type={type}
      record={entry("trip", [{ ...item("file_a"), scanned: false }])}
      state={state}
      onSave={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Open file_a.x" }));
  const viewer = screen.getByRole("dialog");
  // Nobody should take an unchecked file for a checked one.
  expect(viewer).toHaveTextContent("Not checked for viruses");
  fireEvent.keyDown(viewer, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(behind).not.toHaveBeenCalled();
  document.removeEventListener("keydown", behind);
});

it("attaches a file beside an entry with one repeatable request", async () => {
  vi.mocked(uploadFile).mockResolvedValue({ id: "up", file: item("file_n") });
  let tries = 0;
  vi.mocked(api).mockImplementation(async (path) => {
    if (path !== "/changes") return { items: [] };
    if (tries++ === 0) throw new TypeError("Failed to fetch");
    return {};
  });
  const changed = vi.fn().mockResolvedValue(undefined);
  const props = { recordKey: "r_one", onChanged: changed };
  const { rerender } = render(<Attachments {...props} state={state} />);
  choose("Upload a file", "note");
  await screen.findByRole("alert");
  // Somebody else saved something in between.
  rerender(
    <Attachments
      {...props}
      state={{ ...state, household: { ...state.household, version: 9 } }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Try note again" }));
  await waitFor(() => expect(changed).toHaveBeenCalled());
  const sent = vi
    .mocked(api)
    .mock.calls.filter(([path]) => path === "/changes");
  expect(sent).toHaveLength(2);
  expect(sent[0][1]).toEqual(sent[1][1]);
});

it("stops an upload when the entry is closed", () => {
  vi.mocked(uploadFile).mockReturnValue(new Promise(() => {}));
  const { unmount } = render(
    <Attachments recordKey="r_one" state={state} onChanged={vi.fn()} />,
  );
  choose("Upload a file", "note");
  unmount();
  expect(vi.mocked(uploadFile).mock.calls[0][1].signal.aborted).toBe(true);
});

it("deletes removed files for good only after asking", async () => {
  const space = {
    used_bytes: 2048,
    quota_bytes: 4096,
    removed: { count: 2, bytes: 1024 },
  };
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/files"
      ? space
      : { ...space, used_bytes: 1024, removed: { count: 0, bytes: 0 } },
  );
  render(<FileSpace state={state} />);
  const name = "Delete removed files for good";
  fireEvent.click(await screen.findByRole("button", { name }));
  expect(screen.getByText(/This cannot be undone/)).toBeInTheDocument();
  expect(api).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name }));
  await waitFor(() =>
    expect(screen.queryByRole("button", { name })).toBeNull(),
  );
  expect(vi.mocked(api).mock.calls[1]).toEqual(["/files/empty", { count: 2 }]);
});
