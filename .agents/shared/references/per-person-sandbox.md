# Per-person sandbox: keeping each person's data apart and encrypted in a shared app

An app that people other than the owner use, and that stores anything per person, keeps each
person's data apart and encrypted at rest. The `person_sandbox` library
(`system/libs/person_sandbox/`, API in its README) is the template's standard implementation.
This runbook is the procedure.

## When this applies

Apply it to an app when either holds:

- it is (or is about to be) used by anyone besides the owner, through workspace sharing or a link,
  and it stores anything per person: answers, notes, chats, uploads, settings, payments;
- a link-sharing safety review (`.agents/shared/references/link-sharing-safety.md`) rated it
  medium or high for personal data. Moving the personal data into the sandbox is the first safer
  option such a review offers.

An owner-only app (every route refuses visitors) does not need it.

## Rules

- **Agents never open, decrypt, print or summarise anyone's sandboxed data, the owner's included.**
  Never load an app's `.key` outside the app. Listing file and folder names is fine; reading their
  contents is not. Debug with the tests' fake data, never the live store.
- **The encryption is app-held.** The key sits beside the data and travels in the same backup. The
  records are not readable by accident or casual inspection, and agents do not open them, but
  whoever has the files and key could deliberately decrypt them. Never call it end-to-end.
- **Store no identity.** No email, user id, name, recording or transcript reaches disk. The person's
  folder is `u-` + a hash of their user id; `viewer.email` and `viewer.user_id` live for one request.
- **Losing `.key` loses every person's data.** The workspace backup covers `data/`; never move,
  regenerate or delete the key.

## Words used here

- **viewer**: who a request comes from, `person_sandbox.viewer_from_request(request)`.
- **owner data**: the owner's own material the app draws on (their calendar, mail, private notes,
  restricted documents). Visitors never reach it.
- **per-person data**: what each person creates in the app. Lives in `PersonStore`, each person's
  alone, the owner's under `owner`.
- **shared data**: what every user is meant to see (published content, a common catalogue). Stays
  as it is, but only the owner writes it unless the app says otherwise.

## Adding the dependency

In the app's `pyproject.toml` (a user app is a standalone uv project; see
`.agents/shared/references/running-python.md`, "User packages are standalone projects"):

```toml
dependencies = [
    # ...
    "person-sandbox",
]

[tool.uv.sources]
# keep the app-schema line that is already there
person-sandbox = { path = "../../libs/person_sandbox", editable = true }
```

Then, in the app's own directory, `uv lock && uv sync`. Never add `imbue-common` or
`workspace-layout` sources: they arrive through the library.

## Building a new app with it

1. **Add the dependency** as above. Done when `uv run --no-sync python -c "import person_sandbox"` works
   from the app's directory.
2. **Make one store** at module level: `STORE = PersonStore(DATA_DIR, "<app> v1")`. The label names
   the app and the format; it never changes without a re-seal.
3. **Read the viewer on every route that touches per-person or owner data**, through one helper:

   ```python
   def _viewer() -> Viewer:
       try:
           return viewer_from_request(request)
       except IdentityError:
           abort(403)
   ```

   Owner-only routes call `require_owner(_viewer())` (map `NotOwnerError` to 403). Done when every
   route in the app's route table is either owner-only, per-person through `_viewer()`, or shared
   read-only, and you can name which for each.
4. **Keep per-person data in the store**: `STORE.read(viewer, "notes", default=[])`,
   `STORE.write(viewer, "notes", value)`. An app with its own SQLite tables keys rows by
   `viewer.person_key` and seals each text column with `STORE.seal_text(viewer, text)` /
   `STORE.open_text(viewer, stored)`. Files a person uploads are sealed with `seal_bytes` and written
   under `STORE.folder(viewer)`.
5. **Offer "delete my data"** if the app keeps anything a person would want gone:
   `STORE.delete_person(viewer)`.
6. **Add the required tests** (below). Then follow the normal build flow, including the
   back-navigation check.

## Retrofitting an existing app

Work in this order; each step's criterion holds before the next starts. A live app keeps serving
throughout, so make the change through the `update-app` flow.

1. **Inventory** what the app stores and where: every file, folder and table under its data dir
   (`data/.apps/<app>/` or what its runner names), every route that reads or writes it, every place it
   reads outside its own data (connected accounts, other apps' data, `data/uploads`, the secret store).
   Use names and schemas only; never open the records. Done when every stored thing and every route
   appears in one list.
2. **Classify** each item as owner data, per-person data or shared data, and each route as
   owner-only, per-person or shared read-only. When an item mixes people (one table with everyone's
   rows, one file with everyone's entries), it is per-person data that must be split by person.
   When it is unclear whether visitors should see something, ask the owner in plain words before
   going on. Done when nothing is unclassified.
3. **Add the dependency** (above).
4. **Wire the viewer into every route** as in "Building a new app", step 3. Owner data routes become
   owner-only; nothing a visitor can call returns owner data, including through search, export,
   AI prompts built from owner data, or error messages. Done when the route list from step 1 shows
   a viewer check on every non-public route.
5. **Move per-person data into the store**: new writes go through `PersonStore` (or sealed columns
   keyed by `person_key`), and reads come from there.
6. **Migrate what is already on disk**, as code the app runs at start (idempotent), never as a manual
   one-off that reads the data yourself:
   - data already filed by hashed person folder: `STORE.seal_legacy_folders("<old>.json", "<doc>")`;
   - one plaintext file per person elsewhere: `STORE.import_plaintext(person_key(user_id) or "owner",
     "<doc>", path)`. Data keyed by email or raw user id is mapped with `person_key(...)` in the
     migration code; the old identifiers are not carried over;
   - database rows: re-key by `person_key`, replace each text value with `seal_text` where
     `is_sealed_text` is false, then `VACUUM` so no readable copy stays in free pages.
   Leave the plaintext in place on this first pass (the default). Done when the app starts cleanly
   and the migration reports every item sealed or already sealed, with nothing unreadable (it reports
   counts and folder keys, never contents).
7. **Verify, then remove the plaintext.** Check the app as a user would (the owner's view and a
   visitor's, `verify_app.py`), confirm a backup has run since the migration
   (`host-backup-now` or the backup log), then switch the migration to `remove_plaintext=True` /
   `remove_source=True` and restart. It deletes only copies whose sealed version read back equal.
   An `import_plaintext` that finds an existing sealed copy differing from the plaintext keeps the
   plaintext: tell the owner how many, never what they hold. Done when, by file name alone, no
   legacy plaintext file remains (or each one left is accounted for) and both views still work.
8. **Add the required tests** (below) and extend the app's existing tests for the routes you changed.
9. **Check browser navigation.** Exercise the app's existing browser test or, when it has none,
   manually follow links into the changed views and use Back to confirm the previous view is restored.
10. **Re-run the link-sharing safety review** for the app if it is or will be shared by link, so the
    review record matches the new code and its risk reflects the sandbox.

## The required tests

Both go in the app's own test suite, using `person_sandbox.testing`:

- **One person cannot read another's data**, through the app's real routes:

  ```python
  assert_people_isolated(
      save=lambda headers, text: client.put("/api/notes", json={"text": text}, headers=headers),
      load=lambda headers: client.get("/api/notes", headers=headers).get_data(as_text=True),
  )
  ```

  Cover every per-person route pair, not one. Pass `owner_sees_visitors=True` only when the owner
  agreed to an overview of visitors' data.
- **Nothing readable reaches disk**: save a canary as a visitor, then
  `assert_no_plaintext_on_disk(data_dir, CANARY, "<user id>", "<email>")`. Include the identity:
  neither may be stored.

Point the app's data dir at `tmp_path` in tests. `assert_store_isolated(factory)` additionally
proves the store setup itself (folders, copied files, other app labels) when the app builds its
store in a non-standard way.

## What to tell the owner

In plain words, once it is live (see `.agents/shared/references/user-facing-language.md`):

- each person who uses the app sees only their own things; the owner's own data is not reachable
  by them;
- what each person stores is locked with the app's own key, so it is not readable by accident or
  casual inspection, and agents will not open it;
- the honest limit: the key sits beside the data and in the same backup, so someone holding both
  could deliberately unlock it; this does not protect against the workspace's operator;
- what was converted from before and whether any old copies were kept (counts only).

## Worked example

The library's own tests are the pattern in miniature: `store_test.py` shows one visitor unable to read
another's folder, and `testing.py` gives an app the helpers its own isolation and no-plaintext tests
need. An app that already seals data with the same scheme (AES-GCM, a per-person key derived by HKDF
from one master key under an app label, the person key as associated data) can move onto the library
without re-sealing, by passing the label it already used as `app_label`.
