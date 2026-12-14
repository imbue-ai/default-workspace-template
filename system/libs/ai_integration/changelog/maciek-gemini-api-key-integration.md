`agy_exec` names what running `agy` on a Gemini API key takes, for the chat app and the agent launch wrapper to share: the key file an account folder holds (`gemini_api_key`), the `GEMINI_API_KEY` variable and the `modelProvider` setting, and `read_agy_gemini_api_key()`, which reads the key of an account that holds no Google sign-in.

The Google Gemini key hint names both prefixes Google issues keys with (`AIza... or AQ...`).
