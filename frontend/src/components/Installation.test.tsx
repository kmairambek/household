import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { Installation } from "./Installation";
import type { Overview } from "./Installation";
import { api } from "../api";
import { applyLocale } from "../i18n";
import { state } from "../test/fixtures";
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  api: vi.fn(),
}));
const day = "2026-12-31T08:00:00+00:00";
const good: Overview = {
  version: "1.0.0",
  protocol: "household.v1",
  households: 1,
  people: 3,
  assistant: {
    provider: "local",
    offered: ["qwen3:4b"],
    small: "",
    missing: [],
    state: "ok",
    cloud: false,
  },
  speech: { state: "ok", model: "base" },
  storage: {
    database_bytes: 1024 ** 2,
    file_bytes: 0,
    free_bytes: 50 * 1024 ** 3,
    quota_bytes: 20 * 1024 ** 3,
    antivirus: "ok",
  },
  worker: { state: "ok", last_success_at: day },
  backup: {
    state: "ok",
    last_success_at: day,
    bytes: 2048,
    files: 4,
    kept: 2,
    offsite: true,
  },
  telegram: { state: "off", mode: "off" },
};
beforeEach(() => {
  applyLocale("en");
  vi.mocked(api).mockResolvedValue(good);
});

it("says what works, and gives no advice when nothing is wrong", async () => {
  const { container } = render(<Installation state={state} />);
  await screen.findByText("Version 1.0.0");
  expect(screen.getAllByText("Working")).toHaveLength(5);
  expect(container.querySelectorAll(".problem")).toHaveLength(0);
  expect(container.querySelectorAll("code")).toHaveLength(0);
});

it("names what is wrong and the command that helps", async () => {
  vi.mocked(api).mockResolvedValue({
    ...good,
    assistant: {
      ...good.assistant,
      state: "incomplete",
      missing: ["qwen3:4b", "qwen3:1.7b"],
    },
    backup: {
      state: "never",
      last_success_at: null,
      bytes: null,
      files: null,
      kept: null,
      offsite: null,
    },
    storage: { ...good.storage, free_bytes: 1024 ** 3 },
  });
  render(<Installation state={state} />);
  await screen.findByText("ollama pull qwen3:4b && ollama pull qwen3:1.7b");
  screen.getByText("docker compose --profile production up -d backup");
  screen.getByText("Disk almost full");
  screen.getByText("Last success: never");
});

it("checks again on request and keeps the last answer when that fails", async () => {
  render(<Installation state={state} />);
  const again = await screen.findByRole("button", { name: "Check again" });
  vi.mocked(api).mockRejectedValue(new Error("Server away"));
  fireEvent.click(again);
  expect((await screen.findByRole("alert")).textContent).toBe("Server away");
  screen.getByText("Version 1.0.0");
});
