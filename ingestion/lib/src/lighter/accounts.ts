import * as z from "zod";
import { describeError, uniqueBy } from "#src/calls.ts";
import type { LighterClient } from "#src/lighter/client.ts";
import { LighterError } from "#src/lighter/retry.ts";
import type { Batch } from "#src/source.ts";

export type AccountsFile = { accounts?: number[]; l1_addresses?: string[] };

const accountIndex = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);
const l1Address = z.string().regex(/^0x[0-9a-fA-F]{40}$/, "must be an Ethereum address: 0x and 40 hex digits");

/** The shape of a source's `addresses.json`: account indexes, L1 addresses, or both, at least one entry in all. */
export const accountsFileSchema: z.ZodType<AccountsFile> = z
  .object({
    accounts: z.array(accountIndex).min(1).optional(),
    l1_addresses: z.array(l1Address).min(1).optional(),
  })
  .refine((file) => file.accounts !== undefined || file.l1_addresses !== undefined, {
    message: "addresses.json lists no accounts and no l1_addresses",
  });

/** The lookup of one L1 address's accounts, as a call a source can retry from its dead letter. */
export const l1AddressCallSchema = z.object({ kind: z.literal("l1_address"), l1_address: l1Address });
export type L1AddressCall = z.infer<typeof l1AddressCallSchema>;

export const isL1AddressCall = (call: { kind: string }): call is L1AddressCall => call.kind === "l1_address";

// Lowercased, so one address written in two cases is one lookup with one dead letter.
const lookupId = (address: string) => `l1_address:${address.toLowerCase()}`;

const accountsByL1Reply = z.object({ sub_accounts: z.array(z.object({ index: z.number() })) });

/** Lighter's code for an L1 address it has no account for. */
const ACCOUNT_NOT_FOUND = 21100;

export type ResolvedAccounts = {
  /** Listed indexes plus every sub-account of each address that resolved, sorted, without repeats. */
  accounts: number[];
  /** For the source to yield: a failed lookup waits as a dead letter and a lookup that resolved clears one. Absent when no address was looked up. */
  lookups?: Batch<L1AddressCall>;
};

/**
 * Looks up each L1 address in the file and each retried lookup, once. An address the file lists that
 * Lighter does not know is bad input and fails the run. Any other failed lookup only waits as a dead
 * letter, so the accounts that did resolve are still read: a failed call doesn't fail the run.
 */
export async function resolveAccounts(client: LighterClient, file: AccountsFile, retried: L1AddressCall[] = []): Promise<ResolvedAccounts> {
  const indexes = new Set(file.accounts);
  const listed = (file.l1_addresses ?? []).map((l1_address): L1AddressCall => ({ kind: "l1_address", l1_address }));
  const listedIds = new Set(listed.map((call) => lookupId(call.l1_address)));
  // uniqueBy keeps the last of a repeat, so the file's spelling of an address wins over a dead letter's.
  const calls = uniqueBy([...retried, ...listed], (call) => lookupId(call.l1_address));
  const sorted = () => [...indexes].sort((a, b) => a - b);
  if (calls.length === 0) return { accounts: sorted() };
  const failed: Batch<L1AddressCall>["failed"] = [];
  const succeededCallIds: string[] = [];
  for (const call of calls) {
    const id = lookupId(call.l1_address);
    try {
      const reply = await client.get("/api/v1/accountsByL1Address", { l1_address: call.l1_address }, accountsByL1Reply);
      for (const { index } of reply.sub_accounts) indexes.add(index);
      succeededCallIds.push(id);
    } catch (error) {
      if (error instanceof LighterError && error.code === ACCOUNT_NOT_FOUND && listedIds.has(id)) {
        throw new Error(`addresses.json lists ${call.l1_address}, but Lighter has no account for it`);
      }
      failed.push({ id, call, error: describeError(error) });
    }
  }
  return { accounts: sorted(), lookups: { records: [], failed, succeededCallIds } };
}
