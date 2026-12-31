import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api, APIError, downloadBlob } from "../api";
import { state, type } from "../test/fixtures";
import { ExportTemplate, ImportTemplate } from "./TemplateFiles";
import type { TemplateContents } from "./TemplateFiles";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
  downloadBlob: vi.fn(),
}));
const contents: TemplateContents = {
  collections: [
    {
      name: "Plants",
      read: "adults",
      fields: [{ label: "State", kind: "choice", options: ["Fine", "Dry"] }],
    },
  ],
  pages: [
    {
      name: "Garden",
      read: "household",
      text: "What grows here",
      blocks: [
        {
          title: "Thirsty",
          kind: "list",
          text: "",
          filters: [{ field: "State", values: ["Dry"] }],
        },
        { title: "Note", kind: "text", text: "Rain water", filters: [] },
      ],
    },
  ],
  reminders: [{ name: "Water", collection: "Plants" }],
};
const preview = { label: "Garden", description: "", samples: 1, contents };
const file = (text: string) => {
  const chosen = new File([text], "garden.household.json");
  chosen.text = async () => text;
  return chosen;
};
const choose = (text: string) =>
  fireEvent.change(screen.getByLabelText("Choose a template file"), {
    target: { files: [file(text)] },
  });

beforeEach(() => {
  vi.mocked(api).mockReset();
  vi.mocked(downloadBlob).mockReset();
});

it("shows every word of a file first, and sends an unclear request again unchanged", async () => {
  const onApplied = vi.fn().mockResolvedValue(undefined);
  vi.mocked(api).mockResolvedValueOnce(preview);
  render(<ImportTemplate state={state} onApplied={onApplied} />);
  choose('{"format":"household.template.v1"}');
  const region = await screen.findByRole("region", {
    name: "What this file adds",
  });
  for (const words of [
    "Collection: Plants",
    "only adults can see it",
    "State (Fine, Dry)",
    "What grows here",
    "Rain water",
    "Reminder: Water",
  ])
    expect(region).toHaveTextContent(words);
  expect(region).toHaveTextContent("only State: Dry");
  expect(api).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api).mock.calls[0][1]).not.toHaveProperty("confirmed");

  fireEvent.change(screen.getByLabelText("Name for this copy (optional)"), {
    target: { value: "Balcony" },
  });
  const add = screen.getByRole("button", { name: "Add to our household" });
  vi.mocked(api).mockRejectedValueOnce(new TypeError("connection lost"));
  fireEvent.click(add);
  await screen.findByRole("alert");
  const result = { page_keys: ["garden"], type_keys: [], changes: [] };
  vi.mocked(api).mockResolvedValueOnce({ ...result, version: 4 });
  fireEvent.click(add);
  await waitFor(() => expect(onApplied).toHaveBeenCalledOnce());
  const [, first, second] = vi.mocked(api).mock.calls;
  expect(first).toEqual(second);
  expect(first[1]).toMatchObject({
    confirmed: true,
    name: "Balcony",
    with_samples: false,
  });
});

it("says plainly when a file is something else, without asking the server", async () => {
  render(<ImportTemplate state={state} onApplied={vi.fn()} />);
  for (const text of ["not json", "[1]"]) {
    choose(text);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This file is not a Household template.",
    );
  }
  expect(api).not.toHaveBeenCalled();
  vi.mocked(api).mockRejectedValueOnce(
    new APIError("too new", 422, "template_newer"),
  );
  choose("{}");
  await waitFor(() =>
    expect(screen.getByRole("alert")).toHaveTextContent("newer version"),
  );
  expect(screen.queryByRole("region", { name: "What this file adds" })).toBe(
    null,
  );
});

it("makes a file only after showing what is in it and what was left out", async () => {
  vi.mocked(api).mockResolvedValue({
    filename: "garden.household.json",
    file: { format: "household.template.v1" },
    contents,
    added: ["Rooms"],
    left_out: [{ where: "Thirsty", what: "Carer" }],
  });
  render(<ExportTemplate state={{ ...state, resources: [type] }} />);
  fireEvent.click(screen.getByRole("button", { name: "Make a template" }));
  const look = screen.getByRole("button", {
    name: "See what will be in the file",
  });
  expect(look).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Name of the template"), {
    target: { value: "Garden" },
  });
  const [first] = screen.getAllByRole("checkbox");
  fireEvent.click(first);
  fireEvent.click(look);
  const region = await screen.findByRole("region", { name: "In this file" });
  expect(region).toHaveTextContent("need them: Rooms");
  expect(region).toHaveTextContent("Left out of “Thirsty”: Carer.");
  fireEvent.click(screen.getByRole("button", { name: "Save the file" }));
  expect(downloadBlob).toHaveBeenCalledWith(
    expect.any(Blob),
    "garden.household.json",
  );
  // Another choice makes the old file wrong, so it is gone.
  fireEvent.click(first);
  expect(screen.queryByRole("button", { name: "Save the file" })).toBe(null);
});
