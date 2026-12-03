import { DAY_MS, describeError, readJson, systemClock, uniqueBy, type Clock, type Source } from "@ingestion/lib";
import {
  accountsFileSchema,
  createLighterClient,
  isL1AddressCall,
  l1AddressCallSchema,
  lighterEnv,
  resolveAccounts,
} from "@ingestion/lib/lighter";
import * as z from "zod";

const startTime = z
  .union([z.iso.date(), z.iso.datetime({ offset: true })], {
    error: (issue) =>
      issue.input === undefined
        ? "Required"
        : "Expected an ISO date or datetime, such as 2026-10-01 or 2026-10-01T00:00:00Z",
  })
  .transform((value) => Date.parse(value));

const pnlEnv = lighterEnv.extend({ START_TIME: startTime });
export type LighterPnlEnv = z.infer<typeof pnlEnv>;

const RESOLUTIONS = ["1d", "1h"] as const;

const seriesCallSchema = z.object({
  kind: z.literal("pnl"),
  account_index: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
  resolution: z.enum(RESOLUTIONS),
});
const callSchema = z.discriminatedUnion("kind", [seriesCallSchema, l1AddressCallSchema]);
export type PnlCall = z.infer<typeof callSchema>;
type SeriesCall = z.infer<typeof seriesCallSchema>;

const callId = (call: SeriesCall) => `pnl:${call.account_index}:${call.resolution}`;

// Lighter's 1h series covers just under 10 days and answers 22403 for more (catalog/vendors/lighter/NOTES.md,
// Account value). 7 days stays well inside it.
const HOURLY_LOOKBACK_MS = 7 * DAY_MS;
const PERIOD_S = { "1d": 86_400, "1h": 3_600 } as const;

const pnlReply = z.object({ pnl: z.array(z.looseObject({ timestamp: z.number().int() })) });

// Reads each account's whole `1d` series from START_TIME and its last 7 days of `1h` once a run, as two
// calls. Each point is kept as sent, in a record keyed by account, resolution and time: a later run writes
// the same row again, and a point Lighter corrects replaces the old one. Lighter ends a series with a point
// at the request time. That point is open, so it waits for the next run, even when the request time falls
// on the resolution's boundary. A failed L1 address lookup waits as a dead letter of its own, and the
// run still reads the accounts it knows.
export const pnlSource = (clock: Clock = systemClock): Source<LighterPnlEnv, PnlCall> => ({
  name: "lighter",
  table: "pnl",
  env: pnlEnv,
  call: callSchema,
  async *extract(env, retry) {
    // Read inside the run, not at import, so runSource reports a bad addresses.json.
    const file = accountsFileSchema.safeParse(readJson("addresses.json"));
    if (!file.success) throw new Error(`Invalid addresses.json:\n${z.prettifyError(file.error)}`);
    const lighter = createLighterClient(env, clock);
    const nowMs = clock.now();
    const endS = Math.floor(nowMs / 1000);
    const startMs = { "1d": Math.floor(env.START_TIME / DAY_MS) * DAY_MS, "1h": Math.max(env.START_TIME, nowMs - HOURLY_LOOKBACK_MS) };
    const { accounts, lookups } = await resolveAccounts(lighter, file.data, retry.filter(isL1AddressCall));
    if (lookups) yield lookups;
    const own = accounts.flatMap((account_index) =>
      RESOLUTIONS.map((resolution): SeriesCall => ({ kind: "pnl", account_index, resolution })),
    );
    for (const call of uniqueBy([...own, ...retry.filter((call) => call.kind === "pnl")], callId)) {
      try {
        const query = {
          by: "index",
          value: call.account_index,
          resolution: call.resolution,
          start_timestamp: Math.floor(startMs[call.resolution] / 1000),
          end_timestamp: endS,
          count_back: 0,
        };
        const reply = await lighter.get("/api/v1/pnl", query, pnlReply);
        const records = reply.pnl
          .filter((point) => point.timestamp < endS && point.timestamp % PERIOD_S[call.resolution] === 0)
          .map((point) => ({
            id: `${call.account_index}:${call.resolution}:${point.timestamp}`,
            callId: callId(call),
            data: { account_index: call.account_index, resolution: call.resolution, point },
          }));
        yield { records, failed: [], ...(records.length === 0 ? { succeededCallIds: [callId(call)] } : {}) };
      } catch (error) {
        yield { records: [], failed: [{ id: callId(call), call, error: describeError(error) }] };
      }
    }
  },
});

export const lighterPnl = pnlSource();
