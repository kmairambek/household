import { expect, test } from "vitest";
import type { FieldDef } from "../types";
import { columnNames } from "./CsvTransfer";

const field = (key: string, label: string) =>
  ({ key, label, kind: "text" }) as FieldDef;

test("columns carry the names people see, and keys where two are the same", () => {
  expect(
    columnNames([field("field_1a", "What it was"), field("field_2b", "Price")]),
  ).toEqual(["What it was", "Price"]);
  expect(
    columnNames([
      field("field_1a", "Note"),
      field("field_2b", " note "),
      field("place", "Shelf"),
      field("field_3c", "Place"),
    ]),
  ).toEqual(["field_1a", "field_2b", "Shelf", "field_3c"]);
});
