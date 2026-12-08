/**
 * The models an account can run an agent on: what the switch dialog's picker offers for the agent a
 * switch leaves the chat on (a handoff's successor, or a rebind's agent restarted on the account), or
 * for a new chat.
 *
 * Read from ``GET /api/accounts/:id/model-options``, the account-level twin of the per-chat
 * ``/model-options``: a static harness offers its catalog, a dynamic one (codex) the models the
 * account's own codex answers with, asked of the account rather than of one of its agents -- so an
 * account no agent has ever run on has a set too, and an account is never described by another
 * account's models, which its subscription may not match. A Bedrock token account supplies regional model IDs to match against Pi’s installed catalog.
 */

import m from "mithril";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import type { CatalogModelOption } from "./HarnessCatalog";
import { ensureHarnessCatalogs, getHarnessCatalog } from "./HarnessCatalog";
import { accountForAgent } from "./Providers";

interface AccountModelOptionsResponse {
  options?: CatalogModelOption[] | null;
  models?: string[] | null;
}

/** The pickable options for an agent on ``accountId``, in catalog order; empty when nothing is known. */
export async function fetchAccountModelOptions(accountId: string): Promise<CatalogModelOption[]> {
  await ensureHarnessCatalogs();
  const catalog = getHarnessCatalog(accountForAgent(accountId)?.harness);
  const response = await m.request<AccountModelOptionsResponse>({
    method: "GET",
    url: apiUrl("/api/accounts/:accountId/model-options"),
    params: { accountId },
  });
  const options = response.options ?? null;
  if (options !== null) return options.filter((option) => option.in_picker);
  const ids = response.models == null ? null : new Set(response.models);
  return (catalog?.options ?? []).filter((option) => option.in_picker && (ids === null || ids.has(option.id)));
}
