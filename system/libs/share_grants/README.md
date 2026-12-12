# share_grants

The two grants documents of a shared workspace, as records with their parsers,
renderers, and the file locks every writer of them holds:

- `grants` -- `data/.secrets/share_grants.toml`, the people the owner shares
  the workspace (or one of its apps) with: user ids, invited emails, and email
  domains, per scope (`share_gateway/README.md`, "Grants"). `parse_grants`,
  `render_grants`, the invite upgrade that turns an admitted email into its
  user id, `locked_grants_file`, the query for which apps the document
  shares on their own (`Grants.granted_app_names`), and the domain match on
  its own (`GrantList.allows_email_domain`, which the shell's roster lists
  the people a domain grant admitted by).
  Link-only sharing lives here too: `email_domains = ["*"]`
  (`LINK_ONLY_EMAIL_DOMAIN`) on one `[services.<app>]` table admits any
  account the broker vouches for with a non-empty email to that app alone.
  `Grants.allows` counts it only for an app the caller passes in both
  `grantable_service_names` and `link_shareable_service_names` (the gateway
  decides which apps are link-shareable); `Grants.allows_any` never counts
  it, nor does a domain match. At workspace level the entry is inert: it is
  kept in the file but admits nobody, and `Grants.ignored_workspace_wildcard`
  reports it so the gateway can warn. `Grants.link_open_app_names()`
  lists the apps carrying it, and `set_link_only_in_file` turns it on or off
  for one app under the same lock and atomic replace as the invite upgrade,
  creating the file (mode 0600) when enabling with none, and dropping a
  table the wildcard alone filled when disabling. Which apps may carry it is
  `is_link_shareable_app`, over an `apps.toml` row: none of `internal`,
  `system`, `critical` set, where only a literal `false` or a missing key
  counts as off. The gateway admits by it and the shell offers its "Share
  <App> by link" control by it, so the two never disagree.
- `agent_grants` -- `data/.secrets/agent_access/grants.toml` and
  `invites.toml`, the visiting agents admitted by a bearer token and the
  one-time codes they join with (`share_gateway/README.md`, "Visiting
  agents"). The records, their parsers and renderers, the invite codes and
  admission tokens, and the agent-access lock. The one check that needs a key library (that a joining agent's key is
  an Ed25519 OpenSSH key) is the gateway's own, in its `agent_keys` module.
- `json_values` -- the `is_json_object` guard both parsers read TOML tables
  with.

The share gateway writes these files and admits visitors by them; the shell
reads them for the workspace's roster (who may be here) and for which apps
are shared on their own, and its sharing routes (`/api/workspace/sharing...`)
read the grants, and replace them and the identities beside them, for a client
outside the workspace, through `document`: `read_sharing_state`,
`grant_shape_refusals` (the document's shape, never who an account may share
with) and `replace_grants`, which holds the same lock every other writer
does. Both depend on this library rather than on each
other, so neither carries a copy of the other's parser. It imports nothing
outside the standard library, so a bare `python3` can use it too.
