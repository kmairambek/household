import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { VoiceInput } from "./VoiceInput";
import { api } from "../api";
vi.mock("../api", () => ({ api: vi.fn() }));
const config = {
  enabled: true,
  model: "base",
  max_bytes: 8388608,
  max_seconds: 120,
};
it("uploads audio into an editable draft callback without sending an AI request", async () => {
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/agent/speech"
      ? config
      : { text: " Add a book. ", language: "en", duration_seconds: 3 },
  );
  const transcript = vi.fn().mockReturnValue(null);
  render(
    <VoiceInput
      enabled
      open
      disabled={false}
      onBusyChange={vi.fn()}
      onTranscript={transcript}
    />,
  );
  const input = screen.getByLabelText("Upload voice message audio");
  await waitFor(() => expect(input).not.toBeDisabled());
  fireEvent.change(input, {
    target: {
      files: [new File(["sound"], "voice.wav", { type: "audio/wav" })],
    },
  });
  await waitFor(() => expect(transcript).toHaveBeenCalledWith("Add a book."));
  expect(vi.mocked(api).mock.calls.map((call) => call[0])).toEqual([
    "/agent/speech",
    "/agent/transcribe",
  ]);
});
it("cancels an in-flight transcription when closed and ignores its late result", async () => {
  let finish: (value: unknown) => void = () => {};
  vi.mocked(api).mockImplementation((path) =>
    path === "/agent/speech"
      ? Promise.resolve(config)
      : new Promise((resolve) => {
          finish = resolve;
        }),
  );
  const transcript = vi.fn();
  const props = {
    enabled: true,
    open: true,
    disabled: false,
    onBusyChange: vi.fn(),
    onTranscript: transcript,
  };
  const { rerender } = render(<VoiceInput {...props} />);
  const input = screen.getByLabelText("Upload voice message audio");
  await waitFor(() => expect(input).not.toBeDisabled());
  fireEvent.change(input, {
    target: {
      files: [new File(["sound"], "voice.wav", { type: "audio/wav" })],
    },
  });
  await screen.findByLabelText("Cancel voice input");
  const signal = vi.mocked(api).mock.calls[1][2];
  rerender(<VoiceInput {...props} open={false} />);
  expect(signal?.aborted).toBe(true);
  finish({ text: "Private transcript", language: "en", duration_seconds: 2 });
  await Promise.resolve();
  expect(transcript).not.toHaveBeenCalled();
});
it("rejects oversize audio locally without a network transcription", async () => {
  vi.mocked(api).mockResolvedValue({ ...config, max_bytes: 3 });
  render(
    <VoiceInput
      enabled
      open
      disabled={false}
      onBusyChange={vi.fn()}
      onTranscript={vi.fn()}
    />,
  );
  const input = screen.getByLabelText("Upload voice message audio");
  await waitFor(() => expect(input).not.toBeDisabled());
  fireEvent.change(input, {
    target: {
      files: [new File(["too big"], "voice.wav", { type: "audio/wav" })],
    },
  });
  await screen.findByRole("alert");
  expect(api).toHaveBeenCalledTimes(1);
});
it("stops a microphone stream that arrives after permission was cancelled", async () => {
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal(
    "MediaRecorder",
    class {
      static isTypeSupported() {
        return true;
      }
    },
  );
  let finish: (value: MediaStream) => void = () => {};
  const stop = vi.fn();
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: {
      getUserMedia: vi.fn().mockImplementation(
        () =>
          new Promise((resolve) => {
            finish = resolve;
          }),
      ),
    },
  });
  vi.mocked(api).mockResolvedValue(config);
  render(
    <VoiceInput
      enabled
      open
      disabled={false}
      onBusyChange={vi.fn()}
      onTranscript={vi.fn()}
    />,
  );
  await waitFor(() =>
    expect(screen.getByRole("button", { name: "Record" })).not.toBeDisabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "Record" }));
  fireEvent.click(await screen.findByLabelText("Cancel voice input"));
  finish({ getTracks: () => [{ stop }] } as unknown as MediaStream);
  await waitFor(() => expect(stop).toHaveBeenCalledTimes(1));
  expect(
    vi.mocked(api).mock.calls.some((call) => call[0] === "/agent/transcribe"),
  ).toBe(false);
});
it("shows a language mismatch without executing the transcript", async () => {
  vi.mocked(api).mockImplementation(async (path) =>
    path === "/agent/speech"
      ? config
      : {
          text: "Привет",
          language: "ru",
          expected_language: "en",
          language_mismatch: true,
          duration_seconds: 2,
        },
  );
  const transcript = vi.fn().mockReturnValue(null);
  render(
    <VoiceInput
      enabled
      open
      disabled={false}
      onBusyChange={vi.fn()}
      onTranscript={transcript}
    />,
  );
  const input = screen.getByLabelText("Upload voice message audio");
  await waitFor(() => expect(input).not.toBeDisabled());
  fireEvent.change(input, {
    target: {
      files: [new File(["audio"], "hello.wav", { type: "audio/wav" })],
    },
  });
  await screen.findByText(/Transcription language: Russian/);
  expect(transcript).toHaveBeenCalledWith("Привет");
});
