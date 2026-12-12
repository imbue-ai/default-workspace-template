# Link-sharing safety review

An app opened by link admits **anyone** who signs in to a free Imbue account: a stranger, not a
named guest. Before that happens, the app gets a **safety review**: a deterministic scan, your
judgement of the flagged code against the rubric below, a written review record, and the owner's
explicit yes after a plain-English warning. Code: `system/services/share_gateway/src/share_gateway/link_safety.py`.

## When

- Before any app's link is opened, whoever asked.
- When monitoring reports a review as missing, stale (the code changed since), unconfirmed, or
  "riskier than when it was reviewed". A stale review is a new review: start from step 1.

## Steps

1. **Scan.** Run `link-sharing scan <app>` from the repo root. Done when you have the report:
   flags, source directory, fingerprint, and
   each signal with its `file:line` evidence. If the app is not link-shareable (internal, system
   or critical), stop: its link cannot be opened, so tell the owner that instead.
2. **Read the flagged code.** Every signal is a lead, never a verdict: open each evidence line and
   follow it to the route a visitor can reach. Answer, for a visitor who is not the owner:
   what of the owner's information can they see; what can they make the app do on the owner's
   accounts (send, book, pay, change); can they run commands; what can they spend, and is it
   capped; what do visitors share with each other. A write route flagged "without looking at who
   is asking" may be covered by a `before_request` hook or helper: check that it is. A
   `source_not_found` concern means the code runs from outside the workspace and could not be
   read: rate it high unless the owner can show otherwise. Read code only; never open, decrypt or
   summarise the app's stored data, the owner's included. Done when every concern signal is
   explained by what a visitor can actually reach.
3. **Rate the risk** (the highest level any finding reaches):
   - **high**: a visitor can reach the owner's personal data, act as the owner on an external
     account, run commands, or spend on the owner's keys without a cap.
   - **medium**: visitors share state with each other (one visitor sees or changes another's
     things), or can cause uncapped minor costs.
   - **low**: static or public content, or per-person sandboxed data with every owner-only
     action refused to visitors.
4. **Write the record** with `ReviewRecord` and `save_review` (it lands in
   `data/system/link_sharing/reviews/<app>.json`, mode 0600). `signals` is the scan's `to_json()`,
   `code_fingerprint` the scan's fingerprint, `reviewer` your agent name, the owner fields null.
   `personal_data` and `findings` are short plain-English lines the owner reads in the warning:
   "Your Slack messages and to-do list", not "GET /api/items returns ItemList". `safer_options`
   holds only this app's own fixes (a read-only visitor view, owner-only actions, a spending cap,
   hiding the owner's data from visitors): the warning always adds the two standard ones first.
5. **Warn the owner and get an explicit yes.** Show `warning_text(record, <display name>)` in
   chat as it is, then say in one or two sentences of your own what you would do instead, and ask
   whether to open the link anyway. For any app holding personal data, the first safer option is
   giving every visitor a private, locked space: the per-person sandbox,
   `.agents/shared/references/per-person-sandbox.md`. Offer to build it before opening the link.
   Only a clear yes to this warning counts; for high risk, the yes must name the risk ("yes,
   open it even though it's high risk"). Then `link-sharing enable <app> --confirm` (plus
   `--accept-high-risk` for high), which records the yes with `record_owner_confirmation`.
   Done when the link is open with a confirmed fresh review, or the owner chose a safer option
   or declined.

## Monitoring

`link-sharing monitor` (a daily routine) re-scans every link-open app and reports missing,
stale or unconfirmed reviews, signals newly worse than at review time, and new link visitors. It
never closes a link. Each finding tells the owner how to close it; a finding that asks for a
review sends you back to step 1.
