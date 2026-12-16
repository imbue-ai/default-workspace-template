`ShellLayoutClient` takes an optional `op_timeout_seconds` for layout ops. When it is unset, ops fall back to `timeout_seconds`, so callers that don't set it behave as before.
