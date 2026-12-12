# person_sandbox

Per-person encrypted storage for apps shared beyond the workspace's owner. Each signed-in person
gets a folder of their own, named by a hash of their user id; everything in it is sealed with
AES-256-GCM under a key derived from an app-held master key, bound to that person and that app.
The stored records are not readable by accident (no data, email or user id appears in plaintext).
The master key sits beside them and travels in the same backup, so someone deliberately using both
can decrypt them; agents follow the no-decryption rule.

How to adopt it in an app, new or existing, and the rules around it:
`.agents/shared/references/per-person-sandbox.md`.

## API

- `viewer_from_request(request)` / `viewer_from_header(raw)` -> `Viewer(person_key, is_owner, user_id, email, is_agent)`.
  Parses `X-Imbue-Identity` with `workspace_layout.identity.parse_identity_header` (the shell's parser).
  No header = the owner (an in-container caller; `app_schema.request_guard` refuses one from off-loopback).
  `owner: true` = the owner, filed under `owner`. A visitor = `u-` + 24 hex of SHA-256(user id).
  A present header naming nobody raises `IdentityError`; a visiting agent raises `VisitingAgentError`
  unless `allow_agents=True`. `require_owner(viewer)` raises `NotOwnerError`.
- `PersonStore(data_dir, app_label)`: `read(viewer, name, default)`, `write(viewer, name, value)`,
  `documents(viewer)`, `delete(viewer, name)`, `delete_person(viewer)`, `person_keys()`;
  `seal_text` / `open_text` and `seal_bytes` / `open_bytes` for apps that keep their own database
  columns or files; `import_plaintext(...)` and `seal_legacy_folders(...)` to migrate data an earlier
  version kept in the clear (the plaintext is removed only on request and after a verified read-back).
- `sealing`: the primitives (`load_or_create_master_key`, `seal`, `open_sealed`, `seal_text`, `open_text`).
- `testing`: `assert_people_isolated(save, load)`, `assert_store_isolated(store_factory)`,
  `assert_no_plaintext_on_disk(data_dir, *canaries)`, `visitor_headers`, `owner_headers`, `identity_header`.

## On disk

    <data_dir>/.key                              master key, 32 bytes, mode 0600
    <data_dir>/people/<person_key>/<name>.enc    {"v": 1, "nonce": b64, "data": b64}

The HKDF `info` is `"<app_label>:<person_key>"`; the person key is also the AES-GCM associated data.
Change `app_label` only together with a re-seal of everything under it.

## Design choices

The storage boundary uses these fail-closed choices:

- header parse: the shell's parser, so `owner` must be a bool;
- a visitor without a user id is refused, and so is a visiting agent unless `allow_agents`;
- record format: both the versioned JSON record and `enc1:` text, with the version checked;
- an unsealed value on read is an error (`is_sealed_text` is there for migrations);
- key creation: temp file plus hard link, so a race never leaves a torn key, and a loose file mode is
  tightened;
- legacy migration keeps the plaintext until asked, and only after a verified read-back;
- the user id is stripped before hashing.

Known limit: within one person's folder, a document is not bound to its name, so two of the same
person's documents could be swapped by someone with write access to the disk. The v1 record format
does not carry the name; a v2 record that binds it into the associated data would close this.

## Tests

    uv run --no-sync pytest -q system/libs/person_sandbox

This shared library is a root workspace member and uses the root lock and virtual environment.
