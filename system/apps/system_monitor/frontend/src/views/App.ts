/**
 * The page: the header (the app's name on the overview, else the view's name with a way back, and a word when the
 * workspace stops answering), the view the path names, and the Stop or Uninstall question when one is up.
 *
 * The Tailwind scanner reads utility names from the literals in this file: keep every utility name a contiguous
 * literal.
 */

import m from "mithril";

import { makeNoticeDialog } from "@imbue/workspace-ui/src/components/NoticeDialog";
import { breadcrumb } from "@imbue/workspace-ui/src/components/breadcrumb";
import { PAGE_COLUMN_CLASS, pageHeader } from "@imbue/workspace-ui/src/components/page";

import type { StopTarget } from "../models/api";
import { STOP_WORDS } from "../models/format";
import {
  APP_TITLE,
  VIEW_TITLES,
  type MonitorModel,
  type StopQuestion,
  type UninstallQuestion,
} from "../models/monitor";
import { AppsView } from "./AppsView";
import { DiskView } from "./DiskView";
import { Overview } from "./Overview";
import { CpuView, MemoryView } from "./ResourceViews";
import { dot } from "./parts";

export interface AppAttrs {
  model: MonitorModel;
}

const StopDialog = makeNoticeDialog();
const UninstallDialog = makeNoticeDialog();

function header(model: MonitorModel): m.Vnode {
  return m("div", { class: "flex items-start justify-between gap-3" }, [
    m("div", { class: "flex flex-col gap-1" }, [
      model.view === "overview"
        ? null
        : breadcrumb([{ label: APP_TITLE, href: "/", attrs: { "aria-label": "Back to the overview" } }], {
            trail: true,
            extra: "-ml-1.5",
          }),
      pageHeader(model.view === "overview" ? APP_TITLE : VIEW_TITLES[model.view]),
    ]),
    model.isOffline
      ? m(
          "span",
          { class: "offline flex items-center gap-1.5 pt-1.5 type-caption text-content-danger", role: "status" },
          [dot("bad"), "Can't reach the workspace, retrying"],
        )
      : null,
  ]);
}

function stopDialog(model: MonitorModel, question: StopQuestion): m.Children {
  const words = STOP_WORDS[question.target.kind];
  if (question.phase === "failed") {
    return m(StopDialog, {
      title: `Couldn't ${words.verb.toLowerCase()} ${question.name}`,
      body: [question.detail],
      dismissLabel: "OK",
      onDismiss: () => model.dismissStop(),
    });
  }
  const isStopping = question.phase === "stopping";
  const isInUse = question.phase === "in use" || (isStopping && question.isForced);
  return m(StopDialog, {
    title: isInUse ? `${words.verb} ${question.name} anyway?` : words.ask(question.name),
    body: [isInUse ? question.detail : words.then],
    dismissLabel: "Cancel",
    isDismissable: !isStopping,
    actions: [
      {
        label: isStopping ? words.busy : isInUse ? `${words.verb} anyway` : words.verb,
        isDestructive: true,
        isDisabled: isStopping,
        run: () => void model.confirmStop(),
      },
    ],
    onDismiss: () => model.dismissStop(),
  });
}

function uninstallDialog(model: MonitorModel, question: UninstallQuestion): m.Children {
  const isStarting = question.phase === "starting";
  const name = question.app.display_name;
  return m(UninstallDialog, {
    title: `Uninstall ${name}?`,
    body: [
      `A chat will remove ${name} from this workspace, with its shortcut and its place in search. It tells you ` +
        "first what else uses the app. The data the app saved is kept unless you ask the chat to delete it.",
    ],
    dismissLabel: "Cancel",
    isDismissable: !isStarting,
    actions: [
      {
        label: isStarting ? "Starting a chat…" : "Uninstall",
        isDestructive: true,
        isDisabled: isStarting,
        run: () => void model.confirmUninstall(),
      },
    ],
    onDismiss: () => model.dismissUninstall(),
  });
}

export const App: m.Component<AppAttrs> = {
  view({ attrs: { model } }) {
    const onStop = (target: StopTarget, name: string): void => model.askToStop(target, name);
    let body: m.Children;
    switch (model.view) {
      case "overview":
        body = m(Overview, { stats: model.stats, onStop });
        break;
      case "cpu":
        body = m(CpuView, { model, onStop });
        break;
      case "memory":
        body = m(MemoryView, { model, onStop });
        break;
      case "disk":
        body = m(DiskView, {
          disk: model.disk,
          isScanRequested: model.isScanRequested,
          onScan: () => void model.scanDisk(),
        });
        break;
      case "apps":
        body = m(AppsView, {
          apps: model.apps,
          uninstallStarted: model.uninstallStarted,
          onUninstall: (app) => model.askToUninstall(app),
        });
        break;
    }
    return [
      // The shared base style pins the body to the window with its overflow hidden, so the page scrolls here.
      m(
        "main",
        { class: "h-svh overflow-y-auto" },
        m("div", { class: `${PAGE_COLUMN_CLASS} gap-3` }, [header(model), body]),
      ),
      model.stopQuestion === null ? null : stopDialog(model, model.stopQuestion),
      model.uninstallQuestion === null ? null : uninstallDialog(model, model.uninstallQuestion),
    ];
  },
};
