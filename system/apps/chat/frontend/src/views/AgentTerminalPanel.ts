/**
 * The terminal face bound to a specific agent.
 *
 * Opening an agent terminal attaches to that agent's tmux session, which does
 * not exist while the agent is STOPPED -- the ttyd dispatch's `tmux attach`
 * fails immediately. So before mounting the terminal iframe this panel POSTs
 * to the agent's start endpoint and waits for it to resolve -- unless the chat
 * already reports the agent alive, when the iframe mounts at once and no start
 * is announced.
 */

import m from "mithril";
import { Button } from "@imbue/workspace-ui/src/components/Button";
import { apiUrl } from "@imbue/workspace-ui/src/base-path";
import { SeeDetails } from "@imbue/workspace-ui/src/components/SeeDetails";
import { postJson } from "@imbue/workspace-ui/src/models/http";
import { FailureState } from "@imbue/workspace-ui/src/components/FailureButtons";
import { bannerClass } from "@imbue/workspace-ui/src/components/notice";
import { raiseFailureNotice } from "./MessageInput";
import { getShellConnection } from "../shellConnection";
import { plainFailureLines, plainFailureSentence, shownFailureOfLines } from "./failure-lines";
import type { FailureLines } from "./failure-lines";
import { getChatById } from "../models/Chats";
import { isAgentProcessAlive, isAgentProcessDead } from "./agentLiveness";
import { handoffPhaseText } from "./handoff-phase";
import { TerminalFrame } from "./TerminalFrame";

interface AgentTerminalPanelAttrs {
  chatId: string;
  url: string;
  title: string;
}

export function AgentTerminalPanel(): m.Component<AgentTerminalPanelAttrs> {
  let starting = true;
  let startError: FailureLines | null = null;

  /** Start the agent. A start the panel ran on its own, or its in-page failure state's Try again, that fails shows
   *  that state; the Start agent button's failure is told over the composer, where a failed action in a chat goes. */
  async function ensureAgentStarted(chatId: string, isPressed = false): Promise<void> {
    // Defensive: if the panel was constructed without a chatId (e.g. a
    // legacy or corrupt PanelParams entry from a restored layout), there is
    // no agent to start. POSTing to `/api/chats//start` would just 404;
    // skip straight to mounting the iframe with no error banner.
    if (chatId === "") {
      starting = false;
      m.redraw();
      return;
    }
    const start = (): Promise<void> => postJson(apiUrl(`/api/chats/${encodeURIComponent(chatId)}/start`), {});
    try {
      await start();
    } catch (e) {
      // Both ways it is told offer Try again: the composer's notice repeats the start, and so does the failure state.
      const describe = (error: unknown): FailureLines =>
        plainFailureLines(error, "The agent couldn't be started", { retry: "button" });
      if (isPressed) raiseFailureNotice(chatId, { describe, error: e, retry: start });
      else startError = describe(e);
    } finally {
      starting = false;
      m.redraw();
    }
  }

  return {
    oninit(vnode) {
      const chat = vnode.attrs.chatId === "" ? undefined : getChatById(vnode.attrs.chatId);
      if (chat !== undefined && isAgentProcessAlive(chat.active_agent.state)) {
        starting = false;
        return;
      }
      void ensureAgentStarted(vnode.attrs.chatId);
    },

    view(vnode) {
      if (starting) {
        // Drawn as the terminal's first line of output, in its colors and type, so the
        // terminal that replaces it reads as the same surface.
        return m("div", { class: "agent-terminal-starting terminal-placeholder" }, "Starting the agent...");
      }

      // A dead agent has no tmux session, so a mounted ttyd client reconnect-loops
      // against it (spawn `tmux attach`, exit, retry -- several times a second, each
      // attempt claiming the page's focus before the client was patched not to). Same
      // pattern as the shell's stopped-app placeholder: unmount the iframe while
      // the agent is positively dead; the chats push after a start swaps it back in.
      // An untracked id or UNKNOWN state keeps the iframe -- non-evidence is not death.
      const chat = vnode.attrs.chatId === "" ? undefined : getChatById(vnode.attrs.chatId);
      const agent = chat?.active_agent;
      if (chat !== undefined && agent !== undefined && isAgentProcessDead(agent.state)) {
        // A switch stops the process on purpose, and the successor (a handoff) or the restarted
        // agent (a rebind) takes the chat's name: the face reports the phase under that name and
        // offers no Start, which the backend would refuse while the chat converges. The agent's
        // own name is the archival one by then.
        if (chat.handoff !== null) {
          return m(
            "div",
            {
              class:
                "agent-terminal-stopped agent-terminal-switching flex h-full w-full flex-col items-center " +
                "justify-center gap-3 bg-surface-raised",
            },
            [
              m("div", { class: "type-title text-content" }, chat.name),
              m("div", { class: "type-body text-content-subtlest" }, handoffPhaseText(chat.handoff, agent.harness)),
            ],
          );
        }
        return m(
          "div",
          {
            class:
              "agent-terminal-stopped flex h-full w-full flex-col items-center justify-center gap-3 bg-surface-raised px-6",
          },
          [
            m("div", { class: "type-title text-content" }, chat.name),
            startError === null
              ? [
                  m(
                    "div",
                    { class: "type-body text-content-subtlest text-center" },
                    "This agent isn't running, so there's nothing to show here yet.",
                  ),
                  m(
                    Button,
                    {
                      extra: "agent-terminal-start mt-1",
                      onclick: () => {
                        starting = true;
                        void ensureAgentStarted(vnode.attrs.chatId, true);
                      },
                    },
                    "Start agent",
                  ),
                ]
              : // A failed start leaves the agent dead, which lands back on this face.
                m(FailureState, {
                  connection: getShellConnection(),
                  failure: shownFailureOfLines(startError),
                  action: {
                    label: "Try again",
                    onclick: () => {
                      starting = true;
                      startError = null;
                      void ensureAgentStarted(vnode.attrs.chatId);
                    },
                  },
                  extra: "agent-terminal-start-error",
                }),
          ],
        );
      }

      // Even if the start attempt errored, still mount the terminal iframe so
      // the user sees ttyd's own output; the error is surfaced just above it.
      if (startError !== null) {
        return m("div", { class: "flex h-full flex-col" }, [
          m(
            "div",
            {
              class: `${bannerClass("agent-terminal-start-error", "danger", { block: true })} m-2 flex flex-none flex-col gap-1`,
            },
            [plainFailureSentence(startError), m(SeeDetails, { details: startError.details })],
          ),
          m(
            "div",
            { class: "min-h-0 flex-auto" },
            m(TerminalFrame, { url: vnode.attrs.url, title: vnode.attrs.title }),
          ),
        ]);
      }

      return m(TerminalFrame, { url: vnode.attrs.url, title: vnode.attrs.title });
    },
  };
}
