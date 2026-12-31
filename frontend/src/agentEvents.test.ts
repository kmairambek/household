import { expect, it, vi } from "vitest";
import { watchAgent } from "./agentEvents";
it("reads split event frames, ignores other request keys, and sends scoped headers", async () => {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of [
        'data: {"key":"turn-1","stage":"read',
        'ing","revision":2}\n\ndata: {"key":"other","stage":"committing"}\n\n',
        'data: {"key":"turn-1","stage":"completed"}\n\n',
      ])
        controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  const fetcher = vi
    .fn()
    .mockResolvedValue(
      new Response(body, { headers: { "Content-Type": "text/event-stream" } }),
    );
  vi.stubGlobal("fetch", fetcher);
  const stage = vi.fn();
  await watchAgent("turn-1", new AbortController().signal, stage);
  expect(stage.mock.calls.map((call) => call[0])).toEqual([
    "reading",
    "completed",
  ]);
  expect(fetcher.mock.calls[0][1].credentials).toBe("same-origin");
});
