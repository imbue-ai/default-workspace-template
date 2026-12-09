/**
 * The shared tokens stylesheet's source, read from disk: under vitest a stylesheet import (``?raw`` included) comes
 * back empty, since the test runner does not process CSS.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

export const TOKENS_CSS = readFileSync(join(__dirname, "../../../../../libs/workspace_ui/src/tokens.css"), "utf8");
