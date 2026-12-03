import { describeError, readJson, systemClock, uniqueBy, type Clock, type Source } from "@ingestion/lib";
import {
  accountsFileSchema,
  createLighterClient,
  isL1AddressCall,
  l1AddressCallSchema,
  lighterEnv,
  resolveAccounts,
  type LighterEnv,
} from "@ingestion/lib/lighter";
import * as z from "zod";

const accountCallSchema = z.object({
  kind: z.literal("account"),
  account_index: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
});
const callSchema = z.discriminatedUnion("kind", [accountCallSchema, l1AddressCallSchema]);
export type AccountsCall = z.infer<typeof callSchema>;
type AccountCall = z.infer<typeof accountCallSchema>;

const callId = (call: AccountCall) => `account:${call.account_index}`;

const accountReply = z.object({ accounts: z.array(z.looseObject({ index: z.number() })).min(1) });

// Reads each account in addresses.json, and each sub-account of an L1 address there, once a run. The
// reply's `accounts[0]` is kept as sent, in a record keyed by account and read time, so the models can
// set one reading against the next. `read_at` is the time `extract` starts. A retried read is the same
// as the run's own read of that account, so it runs once. A failed L1 address lookup waits as a dead
// letter of its own, and the run still reads the accounts it knows.
export const accountsSource = (clock: Clock = systemClock): Source<LighterEnv, AccountsCall> => ({
  name: "lighter",
  table: "accounts",
  env: lighterEnv,
  call: callSchema,
  async *extract(env, retry) {
    // Read inside the run, not at import, so runSource reports a bad addresses.json.
    const file = accountsFileSchema.safeParse(readJson("addresses.json"));
    if (!file.success) throw new Error(`Invalid addresses.json:\n${z.prettifyError(file.error)}`);
    const lighter = createLighterClient(env, clock);
    const readAt = clock.now();
    const { accounts, lookups } = await resolveAccounts(lighter, file.data, retry.filter(isL1AddressCall));
    if (lookups) yield lookups;
    const own = accounts.map((account_index): AccountCall => ({ kind: "account", account_index }));
    for (const call of uniqueBy([...own, ...retry.filter((call) => call.kind === "account")], callId)) {
      try {
        const reply = await lighter.get("/api/v1/account", { by: "index", value: call.account_index }, accountReply);
        const [account] = reply.accounts;
        yield {
          records: [{ id: `${call.account_index}:${readAt}`, callId: callId(call), data: { read_at: readAt, account } }],
          failed: [],
        };
      } catch (error) {
        yield { records: [], failed: [{ id: callId(call), call, error: describeError(error) }] };
      }
    }
  },
});

export const lighterAccounts = accountsSource();
