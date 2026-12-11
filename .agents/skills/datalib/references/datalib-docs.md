# datalib's own docs

They print from the installed binary: `datalib-step help` (the index), `help
agent` (the agent guide: the HTTP API, logs, troubleshooting), `help
raw-stores` (every source's tables, the blob store, Python), and `help <type>`
(one source's whole page, of which `help <type> <part>` prints one part).

The install script also saved the agent guide as
`/home/user/.local/share/datalib/<version>/docs/agent_user.md`, with
`user/getting_your_data.md` and `user/config_examples/all_sources.toml` beside
it, where `<version>` is the pin SKILL.md's shell setup names. The guide's
other links resolve against
`https://github.com/imbue-ai/datalib/blob/<version>/docs/`.
