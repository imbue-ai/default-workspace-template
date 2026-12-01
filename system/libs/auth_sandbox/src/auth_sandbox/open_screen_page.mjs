#!/usr/bin/env node
// Shows one page on the sandbox's Screen, in the browser latchkey drives for a sign-in and with the session its last
// sign-in left there, so the person who just signed in is still signed in on the page.
//
//   node open_screen_page.mjs <latchkey> <browser executable> <browser state> <url>
//   node open_screen_page.mjs --check <latchkey>
//
// Latchkey has no command that opens a page, so this runs the function its own sign-ins open their browser with
// (`withTempBrowserContext`, which its plugin SDK also hands to plugins): it launches the browser executable through
// Playwright as a sign-in does and restores the cookies of the browser state file, which latchkey keeps encrypted
// under LATCHKEY_ENCRYPTION_KEY. The key is read from the environment and is never an argument. The two modules are
// loaded from beside the `latchkey` executable given, and `--check` only loads them, so the image build fails when a
// latchkey release moves them.
//
// The page stays open until this process is told to stop (SIGTERM or SIGINT), or its window is closed. It always
// ends by exiting, never by returning to latchkey, which would write this browser's state over the one the sign-in
// left; Playwright ends the browser it launched as this process exits.

import { realpathSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const CHECK_OPTION = "--check";
const ENCRYPTION_KEY_VARIABLE = "LATCHKEY_ENCRYPTION_KEY";
const EXIT_FAILED = 1;
const EXIT_USAGE = 2;
// Long enough never to fire twice in a sandbox's life; it only keeps the process waiting.
const KEEP_WAITING_INTERVAL_MS = 2 ** 30;

class UsageError extends Error {}

// The modules sit beside the CLI's entry point, which the `latchkey` executable is a link to.
async function loadLatchkeyModules(latchkeyExecutable) {
  const sourceDirectory = path.dirname(realpathSync(latchkeyExecutable));
  const load = (fileName) => import(pathToFileURL(path.join(sourceDirectory, fileName)).href);
  const { withTempBrowserContext } = await load("playwrightUtils.js");
  const { EncryptedStorage } = await load("encryptedStorage.js");
  if (typeof withTempBrowserContext !== "function" || typeof EncryptedStorage !== "function") {
    throw new Error(`the latchkey in ${sourceDirectory} does not have what opens a sign-in's browser`);
  }
  return { withTempBrowserContext, EncryptedStorage };
}

async function showPage(latchkeyExecutable, browserExecutable, browserStatePath, url) {
  const encryptionKey = process.env[ENCRYPTION_KEY_VARIABLE];
  if (!encryptionKey) {
    throw new Error(`${ENCRYPTION_KEY_VARIABLE} is not set`);
  }
  const { withTempBrowserContext, EncryptedStorage } = await loadLatchkeyModules(latchkeyExecutable);
  const stop = () => process.exit(0);
  process.on("SIGTERM", stop);
  process.on("SIGINT", stop);
  await withTempBrowserContext(
    new EncryptedStorage(encryptionKey),
    { browserStatePath, executablePath: browserExecutable },
    async ({ browser, context }) => {
      setInterval(() => {}, KEEP_WAITING_INTERVAL_MS);
      browser.on("disconnected", stop);
      const page = await context.newPage();
      page.on("close", stop);
      // A page that is slow, or that the person leaves while it loads, is still theirs to use.
      await page.goto(url, { waitUntil: "domcontentloaded" }).catch((error) => {
        console.error(`${url} did not finish loading: ${error instanceof Error ? error.message : String(error)}`);
      });
      await new Promise(() => {});
    },
  );
}

async function main(argv) {
  const isCheck = argv[0] === CHECK_OPTION && argv.length === 2;
  const isPage = argv[0] !== CHECK_OPTION && argv.length === 4;
  // An empty argument is a shell substitution that found nothing, such as no `latchkey` on PATH.
  if (!(isCheck || isPage) || argv.includes("")) {
    throw new UsageError(
      "usage: open_screen_page.mjs <latchkey> <browser executable> <browser state> <url>\n" +
        `       open_screen_page.mjs ${CHECK_OPTION} <latchkey>`,
    );
  }
  if (isCheck) {
    await loadLatchkeyModules(argv[1]);
  } else {
    await showPage(...argv);
  }
}

main(process.argv.slice(2)).catch((error) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(error instanceof UsageError ? EXIT_USAGE : EXIT_FAILED);
});
