import { beforeEach, expect, it, vi } from "vitest";
import { api, APIError } from "./api";
import { acceptOf, fileAddress, fileSize, uploadFile } from "./files";
import type { FileItem } from "./types";

vi.mock("./api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
const photo: FileItem = {
  key: "file_a",
  kind: "image",
  filename: "a.heic",
  mime_type: "image/heic",
  size: 10,
  created_at: "2026-01-01T00:00:00Z",
};
const send = (file: File, id = "u_one") =>
  uploadFile(file, {
    id,
    signal: new AbortController().signal,
    onProgress: () => {},
    waits: [0, 0],
  });
/** A server that keeps what arrives, and can lose an answer on the way back. */
function server(size: number, lose: number[] = []) {
  let received = 0;
  let calls = 0;
  const parts: [string, number][] = [];
  vi.mocked(api).mockImplementation(async (path, data, _signal, headers) => {
    if (path === "/files/uploads")
      return { id: "one", received, part_bytes: 4 };
    if (path.endsWith("/finish")) {
      expect(received).toBe(size);
      return { id: "one", file: photo };
    }
    const offset = Number(headers?.["X-Upload-Offset"]);
    if (offset !== received)
      throw new APIError("", 409, "upload_offset", { received });
    received += (data as Blob).size;
    parts.push([String(offset), (data as Blob).size]);
    if (lose.includes(calls++)) throw new TypeError("Failed to fetch");
    return { received };
  });
  return parts;
}
beforeEach(() => {
  vi.mocked(api).mockReset();
});

it("sends a file in parts and finishes it", async () => {
  const parts = server(10);
  expect((await send(new File(["0123456789"], "a.txt"))).file.key).toBe(
    "file_a",
  );
  expect(parts).toEqual([
    ["0", 4],
    ["4", 4],
    ["8", 2],
  ]);
});

it("goes on from what the server has when an answer was lost", async () => {
  const parts = server(10, [1]);
  await send(new File(["0123456789"], "a.txt"));
  expect(parts.map(([offset]) => offset)).toEqual(["0", "4", "8"]);
});

it("waits while the server still checks the same file", async () => {
  let asked = 0;
  vi.mocked(api).mockImplementation(async (path) => {
    if (!path.endsWith("/finish"))
      return { id: "one", received: 3, part_bytes: 4 };
    if (asked++ < 2) throw new APIError("", 409, "upload_busy");
    return { id: "one", file: photo };
  });
  expect((await send(new File(["abc"], "a.txt"))).file).toBe(photo);
});

it("does not repeat what the server refused", async () => {
  vi.mocked(api).mockRejectedValue(new APIError("", 422, "file_type"));
  await expect(send(new File(["abc"], "a.txt"))).rejects.toMatchObject({
    code: "file_type",
  });
  expect(api).toHaveBeenCalledTimes(1);
});

it("keeps the first address of a picture, so it is not loaded again", () => {
  const first = fileAddress({ ...photo, ticket: "one" }, "thumb");
  expect(first).toBe("/api/files/file_a/thumb?ticket=one");
  expect(fileAddress({ ...photo, ticket: "two" }, "thumb")).toBe(first);
  expect(fileAddress(photo, "view")).toBe("/api/files/file_a/view");
});

it("offers only what a field takes, and says sizes in words", () => {
  expect(acceptOf(["pdf"])).toBe("application/pdf,.pdf");
  expect(acceptOf()).toContain("video/*");
  expect(fileSize(5 * 1024 * 1024)).toBe("5 MB");
  expect(fileSize(1536)).toBe("1.5 kB");
});
