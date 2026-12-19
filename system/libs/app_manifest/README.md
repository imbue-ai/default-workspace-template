# app_manifest

The models behind a workspace app's two descriptions (a third, the OpenAPI document of its HTTP API, is the app SDK's `imbue.app_sdk.api_schema`):

- **The manifest**, `system/apps/<package>/app.toml`: an app's static
  declarations (name, display name, a one-line description, the path of its
  API document, icon, its memory-shedding priority, whether
  it is critical, whether it stops once no window shows it, whether it is part
  of the workspace itself (which the minds Share tab lists under its System
  group), its supervisord program, the launch paths the desktop opens windows
  at, the shortcut a new desktop is seeded with, the messages from the Imbue
  Studio chrome it takes, and what it owns outside its own directory). The
  schema is `contracts.md`
  section 2 of the desktop interface (`docs/system/blueprint/desktop-interface/`),
  which carries
  section 2 of the workspace app model
  (`docs/system/blueprint/workspace-app-model/`) forward without its instance
  fields.
- **The registry**, `data/.state/apps.toml`: the runtime record of registered
  apps, written only by `system/scripts/forward_port.py` (which copies the
  manifest's fields onto the row at registration and adds the URL and the
  origin label). The row shape is `contracts.md` section 3.

It also holds the model of the **app record**, `system/config/apps/<name>.toml`:
what this workspace records about an app its agent built or installed, which
`app-install` writes and the footprint reads.

## API

- `app_manifest.manifest`: `AppManifest` (pydantic, `extra = "forbid"`; every
  cross-field rule of the contract is a validator), `LaunchPath`
  (`id`, `label`, `path`, `method` (`GET`, the default, opens a window at the
  path with the params as its query; `POST` posts them to the path and opens a
  window at the path the app answers), `params`, `presets` (fixed name-value
  pairs sent with every launch), and an optional `text_param`, `draft_param`,
  or `mention_param` naming the one of its params the desktop fills with typed
  text, sent or drafted, or with a mention of the person whose tray entry was
  clicked, or an `app_params` pair (`name`, `display_name`) naming the two
  distinct params the desktop fills with the app whose window's "Chat about
  this app" button was pressed; a path with `app_params` may also name a
  `text_param`, a third param, which the desktop fills with the text of an ask
  from a page of that app (`shell:ask-agent`) and which does not make the path
  a launcher row; `client_id`, `desktop_id`, and `window_path`
  are reserved for the shell's launch envelope and can name neither a param
  nor a preset; `open` is reserved for the root launch path the shell
  synthesizes for an app that declares none), `LaunchPathMethod`,
  `MessageHandler` (`type`, a `MessageType`: a lowercase prefix, `:`, and a
  lowercase kebab-case name, never `shell:`, unique within the manifest; and
  exactly one of `path`, the route under the app's origin the shell posts each
  message of that type to, shaped like a launch path, or `show`, the
  `PageTemplate` of the app's page the shell shows for it, with `showing`, the
  templates of the app's other pages that count as already showing it, and
  `reload_when_raised`, whether a window the message raises at the `show` page
  itself has its page reloaded, both only beside `show`), `KeybindingAction`
  (`id`, a `KeybindingActionId` unique within the manifest; `label`, a
  `KeybindingActionLabel`; and
  `default_chords`, the chords that trigger it out of the box, whose grammar
  the `workspace_profile` library checks),
  `DefaultShortcut`
  (`launch`, `mode`; the manifest's `default_shortcut` is one table or an
  array of them, read as `default_shortcuts`; the manifest's
  `seeds_shortcuts = false` keeps them off every desktop, leaving the app in
  the launcher alone), `ShortcutMode`, `WindowSettings` (the optional
  `[window]` table, each key on its own: `title_bar`, a `TitleBarStyle` of
  `standard`, the default, `compact`, a small panel's bar with a smaller
  minimum size, or `preview`, the bar a preview frame's registration gives it; `can_maximize`, `true` by default, `false` for windows
  never maximized, snapped, or made fullscreen; `fits_content_height`,
  `false` by default, `true` for windows whose height the page sets; and
  `opens_at`, a `WindowOpensAt` of `cascade`, the default, or `bottom_left`,
  with `open_width` and `open_height`, positive whole pixels or absent, for
  where and at what size a window first opens),
  `AppReference` (`path`, optional `note`),
  `ScopeRules` (`exclude`), `PreviewSpec` (the optional `[preview]` table: how
  a throwaway instance boots, with named free ports, a scratch copy of the
  directories it names, and placeholders in its command, args, and env;
  absent, it is `scaffold_preview_spec(name)`, the build-app convention, so
  every app previews by construction), `AppTheming` (the optional `[theming]`
  table: how far the app takes part in workspace themes, a `ThemingMode` of
  `tokens` (the default), `parts`, or `none`, and for `parts` the `AppPart`s
  a theme may style, each an `AppPartName` unique within the app and a
  description), the fields that say how a user app runs and what it asks of
  a workspace that installs it (`version`, a semantic version, and
  `verified_template`, a `minds-v<version>` template version, both written
  when the app is published; `RunSpec`, the `[run]` table: the `command` of
  the app's main program, its `args` and its `env`; `ServiceSpec`, one
  `[[services]]` entry: a background program run as `<name>-<role>`, whose
  `role` is lowercase words joined by hyphens and unique within the app; in
  both, a `command` is one word (its arguments go in `args`), a text may
  carry only the `{port:main}`, `{port:<name>}` and `{host}` placeholders,
  and an `env` value may hold one kind of quote, and not at either end,
  and no `;` or `#` after a space, which supervisord reads as the start of
  a comment: that is all its environment line can carry; `PortSpec`, one
  `[[ports]]` entry: a port the app listens on beside its main one, with a
  `name` (lowercase words joined by hyphens, unique within the app, never
  `main` and never a service's role), `browser` (a browser reaches it, so
  the app's main program registers it as `<name>-<port name>`, which must
  be a name the registry accepts: 32 characters at most), and
  `number` (the fixed port of an app with no record, which has no record to
  keep an allocated one in; it may be that app's main port, under a name of
  its own, when the app's own code registers it and no program file
  does); a `{port:<name>}` placeholder must name a
  declared port; and the guidance
  for an adopter: `PermissionNote` (`[[permissions]]`), `LlmNote` (`[llm]`),
  `EnvironmentNote` (`[environment]`: `apt`, `npm_global`, `uv_tools`,
  `cargo_crates`, `cargo_default_toolchain`), `AppDependency`
  (`[[dependencies]]`, each name once), `AdaptationNote` (`[[adaptation]]`),
  and `PublishRules` (`[publish] exclude`, globs relative to the app's
  directory)), `load_manifest(path, repo_root=None, mode=ManifestReadMode.TOLERANT)`
  (reads, validates, checks the icon file exists beside the manifest, and --
  against the repo root, given or derived from a `system/apps/<package>/app.toml`
  layout -- that every reference exists, sits neither in the app's own
  directory nor in another app's, and goes through no symlinked directory,
  which git never reports a changed file through; the references of an app
  with a record are the record's, so its manifest's are not checked),
  `ManifestReadMode` (what
  `load_manifest` does with a key the models do not declare, in the manifest
  or in any table or array entry of it: `TOLERANT`, the default, logs a
  warning naming the manifest and the key and ignores it, so a reader still
  reads the manifest of an app installed from a repository whose template is
  newer than this workspace's; `STRICT` fails the load, for a check of a
  manifest this workspace is authoring, and also refuses a `[[references]]`
  or `[wiring]` table beside a record, which `TOLERANT` loads unread
  ("Built-in apps and user apps" below); every other rule holds in both),
  `check_declares_no_record_tables(path, manifest)` (that refusal on its own,
  for `app-install add`, which reads a manifest before its app has a record),
  `check_fixes_no_port_number(path, manifest)` (the same for a port with a
  `number`, which `STRICT` refuses beside a record and `TOLERANT` leaves
  unused: the workspace allocates the ports of an app with a record),
  `repo_root_for_manifest`,
  `app_package_directory`, and `manifest_icon_path(manifest_path, manifest)`.
- `app_manifest.records`: the app record, the file that makes an app a user
  app. `AppRecord` (`name`, which is the file's stem; `package`, the app's
  directory under `system/apps/`; `port`, the loopback port of its main
  program; `ports`, the port given to each further one its manifest
  declares, by name; `origin`, an `AppOrigin` of `local` or `installed`; the
  `upstream_*` fields of an installed app; `dev_repo_url`; the `published_*`
  fields; `verified_template`; and `references`, each a `RecordReference` of
  a path elsewhere in the workspace that uses the app, with a note),
  `record_path(repo_root, name)`, `load_record` (raises
  `AppRecordNotFoundError` for an app with none), `load_all_records`,
  `parse_record` (a record that does not parse, or whose file is not named
  after its app, raises `RecordLoadError`), `render_record` (the file's
  text, the same text for the same record), and `write_record`. Three rules
  about an app's own repository that the installer and GitHub sync both
  read are here too, as plain functions that run no command:
  `REGENERABLE_FILENAMES` (the files in an app's directory that are made
  from other files there, today `uv.lock`) and `modifying_paths(paths)`,
  which keeps the paths that make an installed app modified;
  `app_directory_prefix(record)`, the directory `git subtree` knows the
  app by; and `join_marker_pattern(record)`, the `git log --grep` pattern
  of the commits that join that directory to a history of its own, which
  is how a linked app is told.
- `app_manifest.registry`: `RegistryRow` (absent keys read as the contract's
  defaults; unknown keys are ignored so a newer registration script never hides
  an app from an older reader), `read_registry(path)` (a row that fails
  validation is logged and skipped, and the machine origin's row, `machine`,
  is left out, since it is an origin of the share and no app; an unreadable
  file raises `RegistryReadError`), and `registry_path()` (honours `MINDS_APPS_FILE`,
  default `data/.state/apps.toml` relative to the cwd, exactly like
  `forward_port.py` and `workspace-layout`). `register_app(manifest_path, app_url)` is
  the startup registration every app's entry point calls: through
  `app_registration.forward_port`, the library `system/scripts/forward_port.py`
  runs, it upserts the app's row from its manifest (a re-registration updates
  the row in place), and raises `AppRegistrationError` when the manifest or the
  registration is refused. A disk too full to write the row is not a refusal: the
  app starts and a background thread writes the row once there is room.
  `register_app_now` is the same without that retry, for an entry point that
  `exec`s into another program and so cannot keep the thread.
  `read_origin_label(path, name)` answers
  one app's origin label, or `""` when no such app is registered or the registry
  cannot be read (logged as a warning), for a page that derives another app's
  origin. `SHELL_APP_CONTRACT_PATH` is where the shell's frontend build writes
  the app contract module, which every app serves at `APP_CONTRACT_ROUTE` from
  its own origin (a cross-origin module import carries no cookie, and the
  forwarder refuses it); `SHELL_CONTEXT_MENU_PATH` and `CONTEXT_MENU_ROUTE` are
  the same for the element context menu module built beside it.
- `app_manifest.content_security_policy`: `attach_document_policy(app_or_blueprint,
  overrides=None)` stamps a `Content-Security-Policy` on every HTML response that
  does not set one itself: scripts from the page's own origin plus the page's own
  inline `<script>` blocks (admitted by hash, computed from each response), inline
  styles, images from the page's own origin (plus `data:` and `blob:`), frames of any
  http(s) page, same-origin fetches
  and sockets, no plugins, no `<base>` retargeting, no cross-origin form posts.
  `overrides` replace whole directives for an app that needs more (the browser
  app's `blob:` worklet, the chat's images and media from anywhere, Getting
  Started's thumbnails from the catalog's origin, which `url_origin(url)` gives). `frame-ancestors` is left to the proxy in front of the
  workspace, which appends its own policy. `build_document_policy(html,
  overrides)`, `inline_script_hashes(html)` and `inline_source(text)` (the
  `'sha256-...'` source for one inline script or stylesheet, which the shell's
  parked-port page uses for its stylesheet) are the pieces; a built document
  served with `send_file` is not read and must carry no inline script.
- `app_manifest.scope`: the footprint computation. `compute_app_scope`,
  `compute_skill_scope`, `with_diff_against_base`, and `render_scope_file` build
  the scope file described below; `find_wiring_sections` reads the app's own
  `[program:*]` blocks out of `system/supervisord.conf` and every
  `system/supervisord.conf.d/*.conf` drop-in its `[include]` glob names;
  `find_referencing_manifests(repo_root, target_path)` is the reverse lookup
  from an owned path to the apps that claim it (an app directory with no
  `app.toml` is skipped, and so is an app whose manifest or record fails to
  load, with a warning naming it -- `system/test_app_manifests.py` is the loud
  check for that, so one app's stale reference does not block every other
  creation's footprint). `find_app_record` answers whether an app is a user app
  (it has a record whose `package` is its directory), `resolve_loaded_manifest`
  pairs a manifest with that record, the references read from it, and the
  links to the skills the app carries, and `list_user_app_files` lists what a
  user app owns beside its directory ("Built-in apps and user apps" below).
  `describe_record_reference_problem(repo_root, package, reference)` says why
  a record may not list a reference, by the rules one is read by, which is
  what `app-install reference add` asks before it writes one.
  `compute_skill_scope` refuses a path that does not exist, because git ignores a
  pathspec that matches nothing and a mistyped path would read as "unchanged",
  and refuses the link to a skill an app carries for the same reason.
  `parse_creation_spec`, `compute_creation_scope`, `compute_pass_scope`, and
  `render_pass_scope_file` build the pass scope file behind `app-manifest
  pass-scope`, with `find_fork_point` and `find_departure_point` telling the
  pass's own commits from the lead's, and `read_pass_scope_file` reads one back; `split_against_creations`
  is the diff split both scope files share. `BUILT_IN_EXCLUDES`, `APP_CONVENTIONS`, `SKILL_CONVENTIONS`, and
  `SERVICE_CONVENTIONS` are the fixed lists. Exclude matching is `pathspec`
  gitignore syntax; a failing git command raises `ScopeComputationError` rather
  than reporting an empty diff.
- `app_manifest.hardening`: which creations a harden pass has covered
  ("Hardening markers" below). `HardenedMarker` is the marker file's content;
  `marker_path`, `read_marker`, `write_marker` and `mark_hardened` keep it;
  `list_hardenable_creations` names every creation a pass could cover;
  `compute_hardening` gives one creation's `CreationHardening` (its
  `HardeningState`, the diff base a pass would take, its unsaved paths);
  `compute_hardening_status` groups the ones owed a pass with
  `group_by_overlap` and orders them with `order_passes`.
- `app_manifest.selection` and `app_manifest.workspace_graph`: the test
  selection behind `app-manifest select-tests` (below). `workspace_graph` reads
  what the workspace declares about its packages: the uv workspace members and
  npm packages with their consumers (`python_consumers`, `npm_consumers`), the
  suites that run as their own pytest root, and what a `uv.lock` change
  upgraded and who depends on it (`classify_lockfile_change`). It reads the npm
  workspace through `app_manifest.npm_workspace`, the standard-library-only
  reader `frontends.py` shares (the packages, each build's stamp, whether an
  install matches the lockfile); update-self keeps a byte-identical copy, so an
  edit goes to both (`system/scripts/update_self_mirrors_sync_test.py`).
  `scope.list_changed_files` is the diff both `footprint` and `select-tests`
  read, and `select_tests_for_pass_scope` selects from a pass scope file.
- `app_manifest.critical_reach`: the critical apps a change reaches, behind
  `app-manifest critical-reach` (below). `read_critical_apps` gives each
  critical app with everything whose change reaches it, `match_critical_reach`
  matches paths against them, and `find_critical_reach` and
  `find_critical_reach_for_diff` do both for paths or a diff. It follows the
  runtime edges `workspace_graph.python_runtime_consumers` reads.
- `app_manifest.user_apps`: `user_built_app_names(repo_root, registry)`, the
  apps the workspace's user built that the registry holds, and
  `has_user_built_app(repo_root, registry)`, whether it holds any: a row that is neither
  `system` nor `internal`, registered under its manifest's name by a package
  under `system/apps/` that the root `pyproject.toml` does not list as a
  workspace member, or by a directory there that an app record says this
  workspace built (an app with a manifest and no package, such as a wrapped
  server). The template's own apps never count, and neither does an
  app installed from someone else's repository (its record's `origin` is
  `installed`), a new app's mock frame or a preview: a frame's row belongs to
  no package, and a new app is `internal` by its own manifest until it goes
  real.
- `app_manifest.primitives`: the validated string types (`AppName`,
  `DisplayName`, `KeybindingActionId` (the profile files' action id rule),
  `KeybindingActionLabel` (one line, at most 80 characters), `LaunchPathId`,
  `LaunchParamName`, `LaunchPathValue` (rooted with one
  slash, no query string or fragment, nothing a URL would escape), `MessageType`,
  `PageTemplate` (a path with `{field}` placeholders, starting with one `/` or a
  placeholder, optionally ending in a fixed query string, no fragment),
  `PriorityName`, `ProgramName`,
  `RepoRelativePath`, `ReferencePath`, `ExcludeGlob` (no leading `!`: a
  gitignore negation would re-include a built-in exclude), `ReferenceNote`) and
  the name rule shared with `forward_port.py` (a drift test in
  `system/libs/app_registration/src/app_registration/forward_port_test.py` keeps them identical), with
  `canonical_name_from_title(title)` (the name a user-facing title registers
  as) and `is_name_conflict(candidate_title, taken_names)` (whether a title
  would collide with a name already taken) for apps that mint names from titles,
  and `render_page_template(template, fields)`, the page a `show` handler's
  template names for a message: each placeholder replaced by its string field,
  percent-encoded one path segment at a time, a trailing `/` of the value joining
  the template's following `/` as one slash; it raises `PageTemplateFieldError`
  when a field is missing or not a string or the page is not a rooted path.
- The `app-manifest validate-manifest <path> [--repo-root DIR]` command, for the
  build-app scaffold and tests. It is the authoring check, so it loads the
  manifest in the strict mode: a key the schema does not declare fails it.
  Without `--repo-root` the reference location
  checks run against the root the `system/apps/<package>/app.toml` layout
  implies, and a manifest anywhere else skips them.

## The footprint commands

`app-manifest footprint` writes one creation's scope file: everything a review,
test, freshness, or publish pass may treat as that creation's own. Every path in
it is repo-root-relative, and `--repo-root` (default: the current directory, the
same convention `registry_path()` follows) is what they are relative to.

    app-manifest footprint <manifest> [--repo-root DIR] [--diff-base REF [--diff-ref REF]] [--out FILE]
    app-manifest footprint --for-path <path> [--repo-root DIR] [--diff-base REF [--diff-ref REF]] [--out FILE]
    app-manifest references --for-path <path> [--repo-root DIR]

The positional manifest and `--for-path` are alternatives: the first describes
an app, the second a skill (or any other owned path). Without `--out` the JSON
goes to stdout; with it, the parent directories are created.

```json
{
  "creation": {"type": "app", "name": "slack-inbox", "package": "slack_inbox", "manifest": "system/apps/slack_inbox/app.toml"},
  "primary": ["system/apps/slack_inbox/"],
  "wiring": [{"path": "system/supervisord.conf.d/slack-inbox.conf", "sections": ["program:slack-inbox"]}],
  "references": [{"path": ".agents/skills/slack-inbox-refresh", "note": "...", "kind": "skill"}],
  "context": [],
  "conventions": ["system/apps/README.md", ".agents/skills/harden-worker/references/type-app.md", "docs/system/style_guide.md"],
  "exclude": ["system/vendor/**", "data/**", "**/node_modules/**", "**/dist/**", "**/.venv/**"],
  "diff": null
}
```

- `creation.type` is `app` or `skill` (or `service`, from `pass-scope` below); a
  skill's `package` and `manifest` are null and its `name` is the directory's
  name.
- `primary` is what the creation is: the app's package directory, or the
  `--for-path` path. A directory ends in `/`. A user app's also lists its
  record and the link to each skill it carries, after its directory.
- `wiring` is the supervisord sections the app owns: its own
  `program:<program>` block, every `program:<name>-<role>` sidecar, and, for a
  built-in app, every
  program the manifest's `[wiring] programs` declares (the Screen declares the
  four programs of its stack and its `screen-watch` listener, which exist only
  for it; a declared program with no block is an error). The first label of
  every standalone program is a reserved app name, so the sidecar prefix cannot
  claim an unrelated program. One entry per file a block is written in, so a
  footprint names the file a change would have to edit: the Screen's own
  `program:screen` block is in `system/supervisord.conf.d/screen.conf` and each
  program it declares is in its own drop-in beside it (`screen-xorg.conf`,
  `screen-pulse.conf`, `screen-session.conf`, `screen-neko.conf`,
  `screen-watch.conf`), so its footprint carries all six. Empty when nothing
  runs any of them, which is the normal state before an app is first
  registered.
- `references` copies the app's entries through (a built-in app's manifest's,
  a user app's record's), with `kind` derived from
  the path prefix (`skill`, `shared`, `script`, `service`, `doc`, `other`).
- `context` is the surface a creation is judged against: empty for an app; for a
  `--for-path` scope, the primary directory of every app that references that
  path, each user app's followed by its record. Of each context directory only
  its `app.toml` counts as inside the footprint, and a context record counts
  itself, because a skill's one sanctioned edit outside its own directory is
  the reference to it the owning app gains, in its manifest or, for a user app,
  in its record; a change to the app's code is reported outside.
- `conventions` is a fixed list keyed by creation type, not checked for
  existence.
- `exclude` is the built-in globs followed by the manifest's own, deduplicated,
  all repo-root-relative: a user app's are written with its directory in front.
- `diff` is null unless `--diff-base` is given, and then reports the base's full
  sha, the full sha of the `ref` the diff runs to (HEAD, or what `--diff-ref`
  names, so one tree can answer for a range that ends elsewhere -- what a merge
  commit's first parent changed since the fork, say), every file the diff
  changed (from the three-dot form, so what the base branch did after the fork
  is not the creation's change), and that list split in two:
  `inside_footprint`, the changed files under a `primary` path, a `wiring`
  file, a reference, or a `context` entry's `app.toml`, and `outside_footprint`,
  the changed files under none of those. A file matched by `exclude` is in
  neither. A non-empty `outside_footprint` means either a missing reference or a
  change that does not belong on the branch. `fork_point`, `lockfile_base` and
  `incoming_base` are null and `others` and `incoming` empty: they are
  `pass-scope --lead-ref`'s (below).

### Built-in apps and user apps

A user app is an app with a record, `system/config/apps/<name>.toml`, whose
`package` is the app's directory (`app_manifest.records`); `app-install` writes
it for every app the workspace's agent builds or installs. Every other app is a
built-in one, and its footprint is read as it always was. A user app is one
self-contained directory that is installed into other workspaces, so nothing in
its manifest may depend on the workspace around it:

- **References.** The manifest's `[[references]]` is not read. The paths
  elsewhere in the workspace that use the app are the record's `references`,
  held to the rules of a manifest reference when the footprint is computed:
  each is a literal path that exists, outside every app's directory, reached
  through no symlink. A record that breaks one fails the footprint of its app
  with the record named (`RecordLoadError`), and in a lookup across every app
  that app is skipped with a warning, as an app whose manifest does not load
  is.
- **Wiring.** `[wiring]` is not read. The app owns its own program and one
  `<name>-<role>` program per `[[services]]` entry, which the sidecar rule
  finds; `app-install` generates each one's file, and `app-install check` is
  what fails when one is missing.
- **Excludes.** Each `[scope] exclude` glob is relative to the app's own
  directory, as a pattern in a `.gitignore` there would be: one with a slash
  before its end is anchored to the directory (`seed/**` is
  `system/apps/<package>/seed/**`), and any other matches at every depth
  beneath it (`*.snap` is `system/apps/<package>/**/*.snap`). Such a glob
  cannot reach a reference, so the rule that the excludes may not swallow a
  footprint entry whole refuses the globs that leave nothing of the app (`**`).
- **What the app owns beside its directory.** Its record, the program files
  generated for it (its `wiring`), and the link `.agents/skills/<skill>` to
  each skill it carries under `system/apps/<package>/skills/`. Git reports
  that link as one path and a change to the skill under the app's directory,
  so both are in the footprint. `skill:<name>` for such a skill is the app.

A manifest that still carries `[[references]]` or `[wiring]` beside a record
loads in the tolerant mode with both tables unread: the footprint ignores them,
and `load_manifest` does not check the paths such a `[[references]]` names, so
an installed app's manifest is not held to this workspace's tree. The strict
mode (`app-manifest validate-manifest`) refuses such a manifest, and says that
what else uses the app is listed in its record and that its background
programs are `[[services]]`.

`app-manifest pass-scope` writes the scope file for a harden pass, which covers
every creation one change touched:

    app-manifest pass-scope --creation <type>:<name> [--creation ...] [--repo-root DIR] [--diff-base REF [--diff-ref REF] [--lead-ref REF]] [--out FILE]

Each `--creation` is `app:<registered name or package directory>`,
`skill:<directory under .agents/skills>`, `service:<package under
system/services>`, or `shared:<path under .agents/shared>` (a shared script or
reference, scoped as `--for-path` scopes it). A skill whose entry under
`.agents/skills` is a link into an app's own `skills/` directory is part of
that app, so `skill:<name>` for it is the app's footprint. The file is
`{"creations": [...], "diff": ...}`: one entry per creation, each the scope
`footprint` writes with its `diff` null, and one `diff` for the pass, whose
`inside_footprint` is every changed file some creation's footprint accounts
for (and that creation does not exclude) and whose `outside_footprint` is
every changed file none does. With `--lead-ref` (the branch the pass's branch
was cut from), the diff also tells the pass's own work from other work that
landed in the window, as a worker branched off a shared branch needs: its
`fork_point` is the newest commit of the lead's first-parent history the ref
holds, the pass's own changes are what the ref changes relative to it, every
file of a non-merge commit on the ref's first-parent line since it left the
lead's, and every file of a commit on the lead's first-parent line between the diff base
and the fork point that changed something a footprint accounts for (how the
change being hardened reached the branch; merges are skipped),
`outside_footprint` keeps only those, and `others` lists every changed file
that is neither in a footprint nor the pass's own. A milestone the lead merged
from the pass's branch sits on a second parent there, so it does not move the
fork point; a lead commit the branch merged in does, so what came in with it
is the lead's, while the branch's own commits from before that merge stay its own. `lockfile_base` is the commit a changed `uv.lock` is compared
against to tell what the pass upgraded: the fork point, or the merge base of the
diff base and the fork point when one of the pass's commits before the fork
point changed the lock. `incoming` lists the changed files of the lead's
commits the branch merged in after it left the lead's line (a catch-up): those
from `incoming_base`, the newer of where it left and the window's start, to
the fork point. `incoming_base` is null, and `incoming` empty, when it merged
none within the window. Without `--lead-ref`, `fork_point`, `lockfile_base` and
`incoming_base` are null and `others` and `incoming` empty.
A service has `type` `service`, its directory as
`primary`, and as `wiring` the program named after its package (`host_backup`
runs as `host-backup`) and every `<name>-<role>` one; an app directory with no
`app.toml` yet is scoped the same way. A pass that names one creation twice is
refused, including an app named by both its registered name and its package
directory, or beside a skill it carries.

`app-manifest references --for-path <path>` prints one JSON object per line
(`app`, `manifest`, `path`, `note`) for every app that claims that
path -- directly or as something beneath a referenced directory -- and exits 0
with no output when none does. A built-in app claims what its manifest
references and a user app what its record does. A user app also claims each
skill it carries: the lookup names it for the link `.agents/skills/<skill>`
and for any path under `system/apps/<package>/skills/<skill>/`, with that link
or that directory as `path`.

`priority` is validated for shape only; whether it names a band is checked
against `oom_priority.bands.SERVICE_BANDS` by `system/test_app_manifests.py`
(for the built-in manifests) and resolved at runtime by the memory backstop,
which treats an unknown band name as `user`.

The registration script itself does not import this library: it runs under a
plain `python3` from every supervisord program line, so it stays stdlib-only
and copies the manifest's fields without applying the rules above. The rules
are applied by `validate-manifest` (which the build-app scaffold runs on the
manifest it writes) and by every reader of the registry.

## Hardening markers

A harden pass that merges records what it covered in a marker per creation,
`data/.state/hardening/<kind>/<folder>.json`, named after the creation's own
folder: `app/<package>.json`, `service/<package>.json` or `skill/<name>.json`
(an app that carries skills has the one marker, the app's). It holds the
commit the creation was hardened at, when, and by which operation. It lives
under `data/`, so git never sees it and backups carry it. A creation whose
folder is renamed loses its marker unless the marker is moved with it, and one
deleted leaves a marker nothing reads.

    app-manifest mark-hardened <type>:<name>... --operation crystallize|update|heal [--commit REV] [--repo-root DIR]

writes the marker of each creation at `REV` (default `HEAD`, the merge of the
pass that just landed). A shared script or reference keeps none and is skipped.
A creation that is no longer there is reported, after every other marker is
written.

    app-manifest harden-status [--format text|json] [--repo-root DIR]

prints the passes the workspace still owes, oldest unhardened change first.

- **What is covered.** The apps the workspace built (a record whose origin is
  `local`), the installed apps it has modified outside their regenerable
  files, the services and skills it created, and whatever the template came
  with whose footprint the workspace has changed. A skill an app carries is
  part of that app; a skill listed in `.agents/third-party-skills.toml` is left
  as it came; shared scripts and references are not covered.
- **A creation's state.** `UNMARKED` with no marker, or one naming a commit the
  repository does not hold.
  Otherwise `CHANGED` when its footprint has unsaved work, or a commit on the
  checked-out line after the marker's that an update did not make, and
  `HARDENED` when it has neither.
- **What an update made.** The merge of the upstream template (`update-self:`),
  the commits after it up to the one that records the new version (`version
  history: updated to`), and a rollback of the apply. A merge among those
  commits brought in the workspace's own work, so it still counts. An update
  that recorded no version hides only its merge.
- **The diff base** a pass would take: the marker's commit for a changed
  creation, the template commit the workspace is on for an unmarked built-in,
  and the commit before the creation's first one otherwise. A pass's own is
  the commit all of its creations' bases descend from.
- **Passes.** Creations whose own files and references share a path are one
  pass. A change to a shared configuration file is not a change to the creation
  whose block it holds.
- **Passes from before markers.** `backfill_markers`, which the Caretaker's
  check runs once in each workspace, marks an unmarked creation at the newest
  merge of a harden branch that changed it, when a closed pass ticket under
  `data/.tickets/` or a done report under `data/.tasks/harden/` names it, and
  otherwise at the newest such merge that added test files under its folder.
  It is marked `CLEANUP:` for removal once such workspaces no longer matter.

The command fails when the checked-out history has no `Initial workspace
commit`, since nothing then says which creations the template came with.

## Selecting tests

    app-manifest select-tests --diff-base REF [--diff-ref REF] [--repo-root DIR] [--format text|json]
    app-manifest select-tests --path P [--path P ...] [--diff-base REF] [--repo-root DIR] [--format text|json]
    app-manifest select-tests --scope-file FILE [--repo-root DIR] [--format text|json]

`select-tests` prints the commands that can observe a change, one per line, in
the order to run them, each under a comment saying which changed paths called
for it. Every line runs from the repo root. With `--diff-base` the change is
what the ref changed since it forked from the base (the same three-dot diff as
`footprint`); with `--path` it is the paths given, as the working tree holds
them, and `--diff-base` only names the revision a changed `uv.lock` is compared
against. With `--scope-file`, a harden pass's file from `pass-scope
--diff-base REF --lead-ref REF`, the change is every file of its diff except
`others`: what the pass's footprints account for and the pass's own changes,
but not the other work that landed in the window. A changed `uv.lock`
is then compared against the file's `lockfile_base`. Each `incoming` file also
selects whatever it would of the pass's creations' own suites and npm
packages, and nothing else: no suite has yet run those creations against that
work and the pass's together, while the rest of what it reaches was tested
where it was committed. The root project's own `pyproject.toml` or
`conftest.py` runs the suite of each creation in the pass that the root project
collects rather than the full root suite. A skill also runs on the root
project's dependencies, so a package the root project depends on, or a
`uv.lock` upgrade of one, runs the suite of each skill in the pass. A shared
script in the pass belongs to no package or skill, so each of those runs the
full root suite for it, as a change to the script itself does. An incoming
`uv.lock` is compared from `incoming_base` to the fork point; when that cannot
be read, every creation's own suite runs. A `--diff-base` selection that runs to
the checked-out commit refuses to run while the working tree holds uncommitted
or untracked changes, and names them, since the tests would run against
changes the diff leaves out; a `--scope-file` selection always does, and also
refuses a file with no fork point or whose diff does not run to `HEAD`.

Selection reads only what the workspace declares. A path selects:

- its own tests: the package (`system/{libs,services,apps}/<name>`) or skill
  (`.agents/skills/<name>`) it sits in, or, for a collected test file outside
  both, that file alone -- except for a path in an app's frontend, which
  selects only what the npm package bullet below says;
- its consumers: every workspace member that depends on its package, directly
  or transitively (`pyproject.toml` dependencies and dependency groups), a
  member inside a skill (its `python/` project) selecting the whole skill -- not
  for a test file, which nothing that depends on the package runs, and not for
  a path in an app's frontend, which is built into the app's own bundle;
- for a path in an app other than a test file or a frontend path, the tests
  beneath each directory the app references (a referenced skill
  drives the app's surface);
- the app that references it (`[[references]]`, in a built-in app's manifest
  or a user app's record), or whose program a
  supervisord block holds; a supervisord block also selects
  `oom_priority`'s `oom_tag_service_test.py`, which checks that every program
  block names its OOM band;
- for a user app's record, or the link to a skill it carries, that app;
- for a `uv.lock` change, every member that depends on a package the lock
  upgraded (a package only added selects nothing beyond the member whose
  `pyproject.toml` added it);
- for an npm package, its and its consumers' `npm test`, `npm run lint` and
  `npm run format:check` (and `npm run typecheck` for a package with no build),
  after `app-manifest ensure-frontends`, plus the tests marked `browser` or
  `frontend` of every app whose frontend is among them (and nothing else of
  that app, since no Python code loads its frontend; an app the root suite
  runs runs whole instead, since a marker run over an app none of whose tests
  carry the markers collects nothing, which pytest fails); the npm root's
  configuration and its prebuild script
  (`system/scripts/fetch_mngr_assets.sh`, with the `_mngr_git_auth.sh` it
  sources) select every npm package.

Everything a user app carries in its directory (its skills, routines, and
environment units among the rest) is a path in that app's package. A user app
with no `pyproject.toml` (a wrapped server) is no Python project: it has no
venv to run a suite in, and no selected command names a test file it happens
to hold, so a change to it selects the tests of what it references and the
always-run set, and nothing of its own. The root run leaves those test files
out as well: the root `conftest.py` ignores the directories
`read_projectless_user_apps` names.

A path in no package, skill or npm package, that is not npm root
configuration, a supervisord block, a user app's record or skill link,
`uv.lock`, a guard, a collected test file,
markdown under `.agents/` (agent prose, which only the always-run prose checks
and the apps referencing it read), or other markdown those checks read, runs
the full root suite (`uv run --no-sync pytest` from the repo root), which replaces the
other root-collected commands; so does a change to the root `pyproject.toml` or
`conftest.py`, and a `uv.lock` change that cannot be compared. A `system/*.py`
that is not a test file (a `system/conftest.py`, say) is no guard, so it runs
the full root suite too. So does a path in a package the root project's
`pyproject.toml` depends on, or that one of those packages depends on (other
than a test file or a frontend path), and a `uv.lock` upgrade the root project
depends on directly or through one of those packages: the root project's own
tests, in `system/scripts`, `.agents` and the skills, are its consumers.

A run that can drive a browser comes after `app-manifest ensure-frontends`: a run of
an own-root suite with an npm package beneath it that includes its `browser`
tests, or its files named on their own (those tests skip when the bundles are
missing). A user package's run needs no build: it is no npm workspace package,
so the shared build makes nothing its run uses, and its tests run from its own
directory, where nothing reads this tree's built modules. Its lines come
after `uv sync --locked --project <its directory>`, the one sync the gate
prints: a worker's checkout leaves a user package's venv empty, and that fills
it from the package's own lock without ever rewriting the lock. An app's pages
import the shell's built modules (`_static/app_contract.js` and
`_static/context_menu.js`, in the shell's gitignored `static/`), so when the
tree lacks them, as a fresh worktree does, the full root suite and every
root-collected run of an app come after the build too. A tree that has them,
like the live workspace, gets no build for those runs: the modules change only
when a frontend does, which selects the build itself, and a build in the live
workspace rewrites the bundles the running shell serves.

Every change that is not entirely documentation (README and changelog files
anywhere, and other markdown outside `.agents/` and
`system/{scripts,libs,services,apps}/`, where markdown is prose an agent runs;
but not the markdown `system/test_meta_ratchets.py`'s live-prose checks read:
the root `README.md`, `AGENTS.md` and `CLAUDE.md`, and markdown under
`.agents/`, `docs/` and `data/` outside a changelog, blueprint, specs or vendor
directory) also runs the always-run set: the test files in `system/*.py`, the
cross-cutting `system/scripts` guards, and the checks that read every skill's
prose. The one `system/*.py` left out is `system/test_studio_command_contract.py`,
which runs only when a change touches a path in `STUDIO_COMMAND_CONTRACT_PATHS`
(what Imbue Studio's workspace commands run or read) or a package one of those
paths depends on. A listed guard git does not track (an always-run one, or the OOM band
check a supervisord block selects) fails the selection rather than dropping out
of it. A change made only of documentation selects nothing.

`system/apps/chat` and `system/apps/system_interface` run as their own pytest
roots: workspace members with their own pytest configuration, which the root
configuration ignores. Any other directory it ignores (a vendored subtree such
as `system/vendor/tk`) is no suite, and its tests are never selected. The two
apps' suites deselect their `browser` (and chat its `real_claude` and
`real_codex`) tests by default. Such an app runs everything (`-m ''`) when its
Python changed, its default run when it was reached as a consumer, and only its
tests marked `browser` or `frontend` (`-m 'browser or frontend'`) when only a
frontend it builds changed; reached both ways, it runs its default run and then
only its `browser` tests (`-m browser`), since the default run holds the
`frontend` ones. A changed test file of such an app is not a change to its
Python: nothing else in the suite imports it, so it runs on its own with every
marker (`-m ''`), and a marker run beside it leaves it out (`--ignore`) so none
of its tests runs twice. The selection reads the markers, never the test files.
A run of only some of such a suite's tests (by marker, or changed test files)
passes `--no-cov` when the suite measures coverage, since only a whole run can
reach its coverage floor. When a run includes the chat suite's
`test_no_type_errors`, the test is deselected and its `ty check` printed as a
command of its own, so the two memory peaks do not stack; a run of only the
marked tests includes neither.

A coupling nothing declares (a script run as a subprocess, a service called
over HTTP, a file one component writes and another reads) is invisible to the
selection. When the consumer is an app, listing the path among its references
(its manifest's `[[references]]` for a built-in app, its record's for a user
app) is what makes a change to the path select it.

## The critical apps a change reaches

    app-manifest critical-reach PATH [PATH ...] [--repo-root DIR]
    app-manifest critical-reach --diff-base REF [--diff-ref REF] [--repo-root DIR]

`critical-reach` prints each critical app (`critical = true` in its manifest)
that a change to the paths reaches, one line per app and what of it the change
touched, judged by the tree at the repo root:

    chat <- system/libs/workspace_profile (python dependency)
    system_interface <- system/package-lock.json (npm root)

It prints nothing when the change reaches no critical app. The app is its
registered name, which its `editing critical app <name>` lease is named after.
A path reaches an app through:

- **own tree**: the app's own directory.
- **wiring**: the supervisord file each block that runs the app is written in
  (`system/supervisord.conf.d/<program>.conf`), whose command and environment
  decide what it runs.
- **program**: code its supervisord programs run from elsewhere: the package
  declaring a console script a program's command runs out of `.venv/bin/`
  (the terminal's pty origin runs the terminal package's), and a repo file a
  command names, as its package (the OOM-tagging wrapper every program runs
  under). A `bash -c` script's words count as the command's own, so the setup
  scripts app-install chains before a user app's server reach it too.
- **python dependency**: a Python package that code, or a package inside the
  app's directory, depends on through its `[project] dependencies`,
  transitively. A dependency group or an extra is not installed for the app to
  import, so neither counts here, though both select tests.
- **python root**: the root `pyproject.toml` and `uv.lock`, which resolve the
  virtual environment the app's code runs in, for an app whose code is a
  member of the root uv workspace.
- **npm dependency**: an npm package one of the app's own npm packages depends
  on, transitively.
- **npm root**: the npm root's files every bundle's build reads, for an app
  whose own npm package builds a bundle.

A directory path also reaches every source inside it. A path must be relative
to the repo root: an absolute one, or one with a `..` segment, fails the
command rather than reaching nothing. A manifest that does not load and says
`critical = true`, or cannot be read as TOML, fails the command, since which
apps are critical is then unknown. The update-app skill's careful flow routes,
leases and freshness-checks a change by this command.

## Installing and building the frontends

`app-manifest ensure-frontends` leaves the npm workspace (`system/`) installed
from its lockfile and every bundle built from the tree's sources, doing only
what is out of date, so the gate's every selection, a catch-up's included,
can print it without repeating an install or a build:

- An install that matches `package-lock.json` (npm's record of the tree it
  installed, `node_modules/.package-lock.json`, has every locked entry at its
  version and source, and nothing else) is kept.
- In a git worktree whose install does not, the install of the checkout the
  worktree was made from is hard-linked in when that one matches the
  worktree's lockfile: no `npm ci`, and no second copy on disk. vite's and
  vitest's caches (`.vite*`) are left out, so a run in one checkout never
  writes into a file the other's install shares; npm replaces an install's
  files rather than writing into them, except its record of the install,
  which is copied rather than linked. Otherwise `npm ci` runs.
- The npm root's `prebuild` (the fetch of the mngr assets the bundles embed,
  into `system/vendor/mngr-assets/`) runs every time; it does nothing unless
  the mngr pin moved since the last fetch.
- `npm run build` runs when any package's bundle is missing, was stamped by
  its `postbuild` from other git trees than the checkout holds, was stamped
  before the mngr assets were last fetched, or has uncommitted changes or a
  tracked file written after the stamp in those trees. The stamp names the
  committed trees even when the build ran over uncommitted edits, so an edit
  reverted after the build shows only in the file's newer write. A workspace
  package the bundle builds from that its stamp leaves out counts the same
  way.
