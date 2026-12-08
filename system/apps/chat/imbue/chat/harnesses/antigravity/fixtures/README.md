# Captured agy step payloads

Real `steps` rows lifted from a live agy conversation store (agy 1.1.20), base64-encoded.

They exist because every agy test before them built its payloads with our own
`build_step_payload(...)` helper -- and a synthetic body never reproduced the shape that broke
the decoder. A bug that corrupted 100% of agy tool results passed CI for the life of the
harness because no test had ever seen a real one.

Re-capture with the procedure in `docs/design/antigravity-transcript-schema.md`.

# Captured agy model lists

`agy_model_lists.json` holds the real standard output of `agy --output-format json models` and of
`agy --model <base slug> -p /effort --output-format json`, keyed by the plan of the account that
answered. The model list is per plan and Google changes it without an agy release, so these pin
the output FORMAT the parser reads, not any particular set of models. Re-capture with those two
commands, run with `--settings '{"statusLine": null}'` and `HOME` set to the account's folder.
