# Sources: which work here, and authorizing one

## Contents

- Sources that work through the gateway
- Cloudflare-walled sources
- Authorizing a source

## Sources that work through the gateway

A source is a `[[groups]]` entry with a `type`, and its ingest step names the
method as a params table: `[steps.params.api]` for most services
(`[steps.params.gmail]` or `[steps.params.jmap]` for email), or
`[steps.params.export]` / `[steps.params.mbox]` for files on disk. Reliable
through the Imbue Studio latchkey gateway: **Slack** (`type = "slack"`),
**Linear** (`linear`), **GitHub** (`github`), **Notion** (`notion`), and
**email** (`email`: a Google Takeout `.mbox` on disk, Gmail over Google's API,
or a JMAP server). What each of them mirrors and how is in
`datalib-step help <type> setup`.

## Cloudflare-walled sources

`claude` over claude.ai's `api` method, and `chatgpt`, also work, given a
recent Imbue Studio app. Two things have to hold:

- **The TLS fingerprint.** The Imbue Studio latchkey gateway routes the
  requests that ask for it through datalib's Chrome-impersonating curl. This is
  automatic.
- **The address the request leaves from.** These sites block datacenter
  address ranges outright, so for an agent running remotely the requests have
  to go out through the user's own computer. That happens once desktop proxying
  is on for the service: set `"proxy": true` on the permission request you file
  for it (the `connect-external-service` skill covers proxying through the
  user's desktop), or the user turns it on in that connector's settings.

If a sync of one of these sources returns Cloudflare challenge pages instead of
data, check proxying first; an Imbue Studio app too old to do either is the
other likely cause. Failing both, fall back to an on-disk export (the `claude`
or `chatgpt` source's `export` method) for that data and tell the user why. A
`chatgpt` source can also take both: its export fills in every conversation
first, past the API's rate limit, and the API then downloads only what changed
since (`datalib-step help chatgpt`).

## Authorizing a source

The web-API sources (Slack, Linear, GitHub, Notion, ...) need the user's
credentials, which flow through the same `latchkey` gateway used elsewhere.
When `datalib-step probe` or a sync reports missing credentials or "request
not permitted by the user", request access the way the
`connect-external-service` skill describes: POST a `predefined` permission
request for that service's scope (`slack-api`, `linear-api`, `github-api`,
`notion-api`, ...), wait for the user's approval, then re-run the probe or the
sync. For `claude` or `chatgpt`, set `"proxy": true` on that request
("Cloudflare-walled sources" above). If datalib's own error hint says to run
`latchkey auth set`, ignore it: the gateway refuses that command here, and the
permission request is what works.
