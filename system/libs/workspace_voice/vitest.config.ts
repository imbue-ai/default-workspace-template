import { defineConfig } from "vitest/config";
import { VITEST_NODE_FLAGS } from "@imbue/workspace-ui/src/testing/nodeFlags";

// The library has no build of its own (each app's vite build compiles its source); this
// configures only its tests.
export default defineConfig({
  test: { execArgv: VITEST_NODE_FLAGS },
});
