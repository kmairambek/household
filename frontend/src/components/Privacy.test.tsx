import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { state } from "../test/fixtures";
import type { CloudRequest, State } from "../types";
import { Assistant } from "./Assistant";
import { ConnectRequest } from "./ConnectRequest";
import { OutsideAssistants } from "./OutsideAssistants";
import { Privacy } from "./Privacy";
vi.mock("../api", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  api: vi.fn(),
}));
vi.mock("./VoiceInput", () => ({ VoiceInput: () => null }));
beforeEach(() => vi.mocked(api).mockReset());

const request: CloudRequest = {
  id: "r1",
  model: "big-model",
  status: "waiting",
  sends: 0,
  sent_at: null,
  policy: {
    host: "api.example.com",
    name: "Example AI",
    known: true,
    retention_days: 30,
    url: "https://example.com/policy",
    checked: "2026-12-31",
  },
  size: 2048,
  parts: [
    { role: "system", text: "Exact instructions" },
    { role: "user", text: "Exact question" },
  ],
  raw: "{}",
  answer: "",
};
const cloud: State = {
  ...state,
  agent: {
    ...state.agent,
    provider: "cloud",
    cloud: true,
    mode: "",
    modes: ["local", "cloud"],
    preview: true,
    policy: request.policy,
  },
};
const assistant = (turns: unknown[]) => {
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/agent/history") return { items: [] };
    turns.push(data);
    return turns.length === 1
      ? { approval: request }
      : { message: "Done", change: null };
  });
  render(
    <Assistant
      state={cloud}
      open
      onStatus={vi.fn()}
      close={vi.fn()}
      onChanged={vi.fn().mockResolvedValue(undefined)}
      onError={vi.fn()}
    />,
  );
  fireEvent.change(screen.getByLabelText("Message your assistant"), {
    target: { value: "Use dark mode" },
  });
  fireEvent.click(screen.getByLabelText("Send message"));
};

it("shows the exact text and sends only after the person agrees", async () => {
  const turns: Record<string, unknown>[] = [];
  assistant(turns);
  await screen.findByText("Send this to Example AI?");
  expect(screen.getByText("Exact instructions")).toBeInTheDocument();
  expect(screen.getByText("Exact question")).toBeInTheDocument();
  expect(screen.getByLabelText("Send message")).toBeDisabled();
  expect(turns).toHaveLength(1);
  fireEvent.click(screen.getByText("Send", { selector: "button" }));
  await screen.findByText("Done");
  expect(turns[1]).toMatchObject({
    message: "Use dark mode",
    idempotency_key: turns[0].idempotency_key,
    approve_request: "r1",
    approve_rest: false,
  });
});

it("sends nothing when the person declines, and keeps the message", async () => {
  const turns: Record<string, unknown>[] = [];
  assistant(turns);
  fireEvent.click(await screen.findByText("Don’t send"));
  await screen.findByText("Cancelled. Nothing more was sent.");
  expect(turns).toHaveLength(1);
  const box = screen.getByLabelText("Message your assistant");
  expect(box).toHaveValue("Use dark mode");
  expect(box).toBeEnabled();
  fireEvent.click(screen.getByLabelText("Send message"));
  await screen.findByText("Done");
  expect(turns[1]).not.toHaveProperty("approve_request");
  expect(turns[1].idempotency_key).not.toBe(turns[0].idempotency_key);
});

it("lets a person choose where messages go and read what was sent", async () => {
  const saved = vi.fn();
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/agent/privacy") return saved(data);
    if (path === "/agent/receipts")
      return { items: [{ ...request, status: "answered", sends: 2 }] };
    if (path === "/agent/receipts/r1")
      return { ...request, status: "answered", answer: "Exact answer" };
    return {};
  });
  const reload = vi.fn().mockResolvedValue(undefined);
  render(<Privacy state={cloud} onReload={reload} />);
  expect(screen.getByLabelText(/Follow the household/)).toBeChecked();
  expect(screen.queryByLabelText(/My own ChatGPT plan/)).toBeNull();
  fireEvent.click(screen.getByLabelText(/Only this server/));
  await waitFor(() => expect(reload).toHaveBeenCalled());
  expect(saved).toHaveBeenCalledWith({ mode: "local", preview: true });
  fireEvent.click(
    screen.getByLabelText(/Show me the exact text before anything leaves/),
  );
  await waitFor(() =>
    expect(saved).toHaveBeenLastCalledWith({ mode: "", preview: false }),
  );
  fireEvent.click(await screen.findByText("Show text"));
  expect(await screen.findByText("Exact answer")).toBeInTheDocument();
});

it("says when a choice is no longer allowed instead of switching", () => {
  vi.mocked(api).mockResolvedValue({ items: [] });
  render(
    <Privacy
      state={{
        ...cloud,
        agent: {
          ...cloud.agent,
          enabled: false,
          mode: "cloud",
          modes: ["local"],
        },
      }}
      onReload={vi.fn()}
    />,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("no longer available");
  expect(screen.getByLabelText(/The household’s cloud model/)).toBeChecked();
});

it("connects a person's own plan from the address their browser ended on", async () => {
  const sent: [string, unknown][] = [];
  vi.mocked(api).mockImplementation(async (path, data) => {
    sent.push([path, data]);
    if (path === "/agent/receipts") return { items: [] };
    if (path === "/agent/account/start")
      return { url: "https://auth.example/authorize" };
    if (path === "/agent/account/finish")
      return {
        connected: true,
        model: "plan-model",
        models: [{ id: "plan-model", label: "Plan model" }],
      };
    return { connected: false, model: "", models: [] };
  });
  render(
    <Privacy
      state={{
        ...cloud,
        agent: { ...cloud.agent, modes: ["local", "account"] },
      }}
      onReload={vi.fn()}
    />,
  );
  fireEvent.click(await screen.findByText("Connect my ChatGPT plan"));
  expect(await screen.findByText(/Sign in with ChatGPT$/)).toHaveAttribute(
    "href",
    "https://auth.example/authorize",
  );
  fireEvent.change(screen.getByLabelText("Address your browser ended on"), {
    target: { value: "http://127.0.0.1:8088/callback?code=x" },
  });
  fireEvent.click(screen.getByText("Finish connecting"));
  expect(await screen.findByText("Plan model")).toBeInTheDocument();
  expect(screen.getByLabelText(/My own ChatGPT plan/)).toBeInTheDocument();
  expect(sent).toContainEqual([
    "/agent/account/finish",
    { address: "http://127.0.0.1:8088/callback?code=x" },
  ]);
});

it("gives the address only when the owner has allowed outside assistants", () => {
  const allow = vi.fn();
  const { rerender } = render(
    <OutsideAssistants owner allowed={false} busy={false} onAllow={allow} />,
  );
  expect(screen.queryByLabelText("Address for your assistant")).toBeNull();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(allow).toHaveBeenCalledWith(true);
  rerender(
    <OutsideAssistants owner={false} allowed busy={false} onAllow={allow} />,
  );
  expect(screen.getByRole("checkbox")).toBeDisabled();
  expect(screen.getByLabelText("Address for your assistant")).toHaveValue(
    window.location.origin + "/mcp",
  );
});

const question = {
  client: "Example Assistant",
  goes_to: "assistant.example",
  on_this_computer: false,
  scopes: ["read", "write"],
  household: "Test home",
  member: "Test member",
  role: "owner",
  allowed: true,
  enabled: false,
  problem: "",
};
const connecting = (extra: object, answers: unknown[]) => {
  window.history.replaceState(
    {},
    "",
    "/connect?client_id=c1&redirect_uri=https%3A%2F%2Fassistant.example%2Fcallback&state=s1",
  );
  vi.mocked(api).mockImplementation(async (path, data) => {
    if (path === "/auth/session") return { authenticated: true };
    if (path === "/account")
      return { households: [{ id: "h-one", name: "Test home" }] };
    if (path === "/connect/question") return { ...question, ...extra };
    answers.push(data);
    return { redirect: "https://assistant.example/callback?code=1" };
  });
};

it("asks before an outside assistant gets access", async () => {
  const answers: unknown[] = [];
  const leave = vi.fn();
  connecting({}, answers);
  render(<ConnectRequest leave={leave} />);
  expect(
    await screen.findByText("Example Assistant wants to connect"),
  ).toBeInTheDocument();
  expect(
    screen.getByText(/also allows outside assistants for the whole/),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByText("Allow"));
  await waitFor(() =>
    expect(leave).toHaveBeenCalledWith(
      "https://assistant.example/callback?code=1",
    ),
  );
  expect(answers[0]).toMatchObject({
    client_id: "c1",
    state: "s1",
    allow: true,
    allow_changes: false,
    enable: true,
  });
});

it("does not offer Allow to somebody who may not decide", async () => {
  const answers: unknown[] = [];
  const leave = vi.fn();
  connecting({ role: "adult" }, answers);
  render(<ConnectRequest leave={leave} />);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "The household owner has not allowed outside assistants.",
  );
  expect(screen.queryByText("Allow")).toBeNull();
  fireEvent.click(screen.getByText("Don’t allow"));
  await waitFor(() => expect(leave).toHaveBeenCalled());
  expect(answers[0]).toMatchObject({ allow: false, enable: false });
});
