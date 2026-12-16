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

# A captured agy model call

`agy_model_call.json` holds one real planner step (`steps` row, captured December 2026) and the `gen_metadata`
row of the model call that produced it, base64-encoded. The planner row carries the call's token
counts (metadata f9) and the generator row the model that answered, which is what the chat's
per-reply usage reads. Expected values match mngr's own common transcript of the same chat:
26913 fresh input, 0 cached, 142 output, `gemini-4-hydrogen`.
