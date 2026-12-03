import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { test, type TestContext } from "node:test";
import { accountsFileSchema, resolveAccounts } from "#src/lighter/accounts.ts";
import { createLighterClient, lighterEnv } from "#src/lighter/client.ts";

const KNOWN = "0x948bD698358dE1c73de0526CA4F592d26986d589";
const UNKNOWN = "0x1111111111111111111111111111111111111111";
// An address whose lookup Lighter answers 503 every time, so it fails after the client's retries.
const DOWN = "0x3333333333333333333333333333333333333333";

async function setup(t: TestContext) {
  const requests: string[] = [];
  const server = createServer((req, res) => {
    const url = new URL(req.url!, "http://lighter");
    requests.push(url.pathname + url.search);
    const address = url.searchParams.get("l1_address");
    const [status, body] =
      address === KNOWN
        ? [200, { code: 200, l1_address: KNOWN, sub_accounts: [{ index: 1000 }] }]
        : address === DOWN
          ? [503, { code: 503, message: "service unavailable" }]
          : [400, { code: 21100, message: "account not found" }];
    res.writeHead(status, { "content-type": "application/json" }).end(JSON.stringify(body));
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => {
    server.closeAllConnections();
    server.close();
  });
  const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  const client = createLighterClient(lighterEnv.parse({ LIGHTER_API_URL: url, LIGHTER_REQUESTS_PER_MINUTE: "60" }), {
    now: () => Date.now(),
    sleep: async () => {},
  });
  return { client, requests };
}

test("resolveAccounts keeps listed indexes and adds every sub-account of each L1 address, sorted and unique", async (t) => {
  const { client, requests } = await setup(t);
  const file = { accounts: [313004, 1000], l1_addresses: [KNOWN] };
  const { accounts, lookups } = await resolveAccounts(client, file);
  assert.deepEqual(accounts, [1000, 313004]);
  assert.deepEqual(lookups, { records: [], failed: [], succeededCallIds: [`l1_address:${KNOWN.toLowerCase()}`] });
  assert.deepEqual(requests, [`/api/v1/accountsByL1Address?l1_address=${KNOWN}`]);
});

test("resolveAccounts asks for no address when the file lists none", async (t) => {
  const { client, requests } = await setup(t);
  assert.deepEqual(await resolveAccounts(client, { accounts: [5] }), { accounts: [5] });
  assert.equal(requests.length, 0);
});

test("a failed lookup waits as a dead letter, and the other accounts still resolve", async (t) => {
  const { client } = await setup(t);
  const { accounts, lookups } = await resolveAccounts(client, { accounts: [5], l1_addresses: [DOWN, KNOWN] });
  assert.deepEqual(accounts, [5, 1000]);
  assert.equal(lookups!.failed.length, 1);
  const [failed] = lookups!.failed;
  assert.equal(failed!.id, `l1_address:${DOWN}`);
  assert.deepEqual(failed!.call, { kind: "l1_address", l1_address: DOWN });
  assert.match(failed!.error, /503/);
  assert.deepEqual(lookups!.succeededCallIds, [`l1_address:${KNOWN.toLowerCase()}`]);
});

test("a retried lookup resolves once, with the file's own lookup of that address, and clears its dead letter", async (t) => {
  const { client, requests } = await setup(t);
  const retried = [{ kind: "l1_address" as const, l1_address: KNOWN.toLowerCase() }];
  const { accounts, lookups } = await resolveAccounts(client, { accounts: [5], l1_addresses: [KNOWN] }, retried);
  assert.deepEqual(accounts, [5, 1000]);
  assert.deepEqual(lookups!.succeededCallIds, [`l1_address:${KNOWN.toLowerCase()}`]);
  assert.equal(requests.length, 1);
});

test("a retried lookup of an address the file no longer lists resolves too, and an unknown one waits again", async (t) => {
  const { client } = await setup(t);
  const retried = [KNOWN, UNKNOWN].map((l1_address) => ({ kind: "l1_address" as const, l1_address }));
  const { accounts, lookups } = await resolveAccounts(client, { accounts: [5] }, retried);
  assert.deepEqual(accounts, [5, 1000]);
  assert.deepEqual(lookups!.failed.map((failed) => failed.id), [`l1_address:${UNKNOWN}`]);
  assert.match(lookups!.failed[0]!.error, /21100/);
});

test("an L1 address Lighter does not know fails the run, naming it", async (t) => {
  const { client } = await setup(t);
  await assert.rejects(
    resolveAccounts(client, { l1_addresses: [UNKNOWN] }),
    /addresses\.json lists 0x1111111111111111111111111111111111111111, but Lighter has no account for it/,
  );
});

test("accountsFileSchema needs accounts or l1_addresses, each with at least one valid entry", () => {
  assert.equal(accountsFileSchema.safeParse({ accounts: [313004], l1_addresses: [KNOWN] }).success, true);
  const message = (value: unknown) => {
    const result = accountsFileSchema.safeParse(value);
    assert.equal(result.success, false);
    return JSON.stringify(result.error!.issues);
  };
  assert.match(message({}), /lists no accounts and no l1_addresses/);
  assert.match(message({ accounts: [] }), /accounts/);
  assert.match(message({ accounts: [-1] }), /accounts/);
  assert.match(message({ l1_addresses: ["0x12"] }), /l1_addresses/);
});
