/**
 * The node flags every frontend's tests run their workers with (vitest's `test.execArgv`).
 * Node 25 turned its own Web Storage on, and without `--localstorage-file` that puts a
 * `localStorage` on the global that reads as undefined; vitest's jsdom environment leaves a
 * global it finds already there, so every test that stores anything fails. Turning it off
 * leaves jsdom's localStorage (or the node environment's polyfill) in place, as on the
 * workspace's pinned Node 24, where the flag changes nothing.
 */
export const VITEST_NODE_FLAGS = ["--no-experimental-webstorage"];
