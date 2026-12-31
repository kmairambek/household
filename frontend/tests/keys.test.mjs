import assert from "node:assert/strict";
import { test } from "node:test";
import { newKey } from "../src/keys.ts";

const uuidV4 =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

test("HTTP LAN fallback uses cryptographic bytes and sets UUID version and variant", () => {
  let calls = 0;
  const sourceWithoutSecureContextUUID = {
    getRandomValues(bytes) {
      calls += 1;
      assert.equal(bytes.byteLength, 16);
      bytes.fill(255);
      return bytes;
    },
  };
  assert.equal(
    newKey(sourceWithoutSecureContextUUID),
    "ffffffff-ffff-4fff-bfff-ffffffffffff",
  );
  assert.equal(calls, 1);
});

test("HTTP LAN fallback produces unique v4 request keys using real crypto", () => {
  const source = { getRandomValues: crypto.getRandomValues.bind(crypto) };
  const keys = new Set(Array.from({ length: 1000 }, () => newKey(source)));
  assert.equal(keys.size, 1000);
  for (const key of keys) assert.match(key, uuidV4);
});

test("secure contexts retain the browser's native UUID implementation", () => {
  const key = "11111111-1111-4111-8111-111111111111";
  assert.equal(
    newKey({
      randomUUID: () => key,
      getRandomValues() {
        assert.fail("Native UUID should be used");
      },
    }),
    key,
  );
  assert.match(newKey(), uuidV4);
});
