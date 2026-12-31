import { createHash, randomBytes } from "node:crypto";
import { expect, request, test } from "@playwright/test";
import { navigate, register } from "./fixtures";

const callback = "https://assistant.example/callback";

test("an outside assistant finds its way in, changes the household and can be turned off", async ({
  page,
  baseURL,
}) => {
  await register(page);
  const outside = await request.newContext({ baseURL });
  const rpc = (token: string, method: string, params: object = {}) =>
    outside.post("/mcp", {
      headers: { Authorization: `Bearer ${token}` },
      data: { jsonrpc: "2.0", id: 1, method, params },
    });

  // It starts with nothing but the address, and reads where to go next.
  const refused = await rpc("none", "tools/list");
  expect(refused.status()).toBe(401);
  const described = refused
    .headers()
    ["www-authenticate"].match(/resource_metadata="([^"]+)"/)![1];
  const resource = await (await outside.get(described)).json();
  const server = await (
    await outside.get("/.well-known/oauth-authorization-server")
  ).json();
  expect(resource.resource).toBe(`${baseURL}/mcp`);
  expect(resource.authorization_servers).toEqual([server.issuer]);
  expect((await outside.get("/.well-known/something-else")).status()).toBe(404);
  const { client_id } = await (
    await outside.post(server.registration_endpoint, {
      data: { client_name: "Example Assistant", redirect_uris: [callback] },
    })
  ).json();

  // Its person signs in on the household's own page and decides there.
  const verifier = randomBytes(32).toString("base64url");
  const asked = new URLSearchParams({
    client_id,
    redirect_uri: callback,
    response_type: "code",
    code_challenge: createHash("sha256").update(verifier).digest("base64url"),
    code_challenge_method: "S256",
    scope: "read write",
    state: "opaque",
    resource: resource.resource,
  });
  await page.route("https://assistant.example/**", (route) =>
    route.fulfill({ contentType: "text/html", body: "Back at the assistant" }),
  );
  await page.goto(`${server.authorization_endpoint}?${asked}`);
  await expect(
    page.getByRole("heading", { name: "Example Assistant wants to connect" }),
  ).toBeVisible();
  await expect(
    page.getByText("This also allows outside assistants"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Allow", exact: true }).click();
  await expect(page.getByText("Back at the assistant")).toBeVisible();
  const back = new URL(page.url()).searchParams;
  expect(back.get("state")).toBe("opaque");
  expect(back.get("iss")).toBe(server.issuer);
  const tokens = await (
    await outside.post(server.token_endpoint, {
      form: {
        grant_type: "authorization_code",
        code: back.get("code")!,
        client_id,
        code_verifier: verifier,
        redirect_uri: callback,
      },
    })
  ).json();

  const call = async (name: string, args: object) => {
    const answer = await (
      await rpc(tokens.access_token, "tools/call", { name, arguments: args })
    ).json();
    expect(answer.result.isError, JSON.stringify(answer)).toBe(false);
    return JSON.parse(answer.result.content[0].text);
  };
  const proposal = await call("propose_change", {
    summary: "Keep board games",
    operations: [
      {
        op: "schema.put_type",
        key: "game",
        definition: {
          label: "Game",
          plural: "Board games",
          title_field: "name",
          fields: [{ key: "name", label: "Name", kind: "text" }],
        },
      },
    ],
  });
  expect(proposal.saved).toBe(false);
  await call("apply_change", { proposal_id: proposal.proposal_id });

  // The family sees what it did, and the owner can close the door.
  await page.goto("/");
  await navigate(page, "Activity");
  await expect(page.getByText("Keep board games")).toBeVisible();
  await expect(page.getByText(/Outside assistant/).first()).toBeVisible();
  await navigate(page, "Connections");
  await expect(page.getByText("Example Assistant · Assistant")).toBeVisible();
  await page.getByLabel(/Allow outside assistants for this household/).click();
  await expect(
    page.getByText("Outside assistants are off and disconnected."),
  ).toBeVisible();
  expect((await rpc(tokens.access_token, "tools/list")).status()).toBe(401);
});

test("a person can keep the assistant away from their own messages", async ({
  page,
}) => {
  await register(page);
  await navigate(page, "Connections");
  const none = page.getByLabel(/No assistant for me/);
  // The simulator is on for this server, so there is something to choose.
  await none.click();
  await expect(none).toBeChecked();
  await page.reload();
  await expect(page.getByLabel(/No assistant for me/)).toBeChecked();
  await page.getByLabel(/Follow the household/).click();
  await expect(page.getByLabel(/Follow the household/)).toBeChecked();
});
