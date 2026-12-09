/**
 * What a catalog listing's details say and do, for the pop-over a Showcase card opens: what the listing needs
 * connected before it runs, its write-up as paragraphs, and the two ways to take it on. A template is adopted into
 * this workspace, or a new workspace is made from it; a published app is added to this workspace, or a new
 * workspace is made with it installed. All four start a chat; these helpers own what the chat is told.
 */

import type { CatalogApp, CatalogListing, CatalogRequiredAccount, CatalogTemplate } from "../models/TemplateCatalog";
import { writeUpParagraphs } from "../models/TemplateCatalog";

/** One line of the "Needs" list: what the adopter has to have in hand before the template or app runs. */
export interface TemplateRequirement {
  label: string;
  detail: string;
}

/** What a template and an app both say they need. */
export interface CatalogNeeds {
  required_accounts: CatalogRequiredAccount[];
  required_secrets: string[];
  needs_ai: boolean;
  apt_packages: string[];
}

/**
 * Everything a template or an app needs, in the order it costs the adopter: accounts to connect
 * (one line per scope, its permissions behind it), then a model, then keys, then system packages.
 */
export function templateRequirements(template: CatalogNeeds): TemplateRequirement[] {
  const permissionsByScope = new Map<string, string[]>();
  for (const account of template.required_accounts) {
    const permissions = permissionsByScope.get(account.scope) ?? [];
    if (!permissions.includes(account.permission)) permissions.push(account.permission);
    permissionsByScope.set(account.scope, permissions);
  }
  const requirements: TemplateRequirement[] = [];
  for (const [scope, permissions] of permissionsByScope) {
    requirements.push({ label: `Connect ${scope}`, detail: permissions.join(", ") });
  }
  if (template.needs_ai) {
    requirements.push({ label: "An AI model", detail: "it reasons over what it reads" });
  }
  for (const secret of template.required_secrets) {
    requirements.push({ label: secret, detail: "a key you supply" });
  }
  if (template.apt_packages.length > 0) {
    requirements.push({ label: "System packages", detail: template.apt_packages.join(", ") });
  }
  return requirements;
}

/** Adopt a template into this workspace: the first message of the chat "Make it mine" starts. */
export function adoptTemplateMessage(template: CatalogTemplate): string {
  return `/use-template ${template.repository_url}`;
}

// What both create-a-workspace requests end on: where the agent finds how, and what the user is owed.
const CREATE_WORKSPACE_REQUEST_TAIL =
  "(the imbue-studio skill can create one). Walk me through anything it needs from me, like permissions " +
  "or accounts, and tell me when it is ready.";

/** Have a new workspace made from a template: the first message of the chat that action starts. */
export function createMachineFromTemplateMessage(template: CatalogTemplate): string {
  return (
    `Please create a new Imbue Studio workspace for me from the template at ${template.repository_url} ` +
    CREATE_WORKSPACE_REQUEST_TAIL
  );
}

/** Add a published app to this workspace: the first message of the chat "Add to this workspace" starts. */
export function installAppMessage(app: CatalogApp): string {
  return `/install-app ${app.repository_url}`;
}

/**
 * Have a new workspace made with a published app installed: the template request above with the
 * app's repository in the template's place, and worded so the agent does not take it for one (a
 * workspace is never created from an app's repository; the app is installed into a new one).
 */
export function createWorkspaceWithAppMessage(app: CatalogApp): string {
  return (
    `Please create a new Imbue Studio workspace for me with the app at ${app.repository_url} installed in it ` +
    CREATE_WORKSPACE_REQUEST_TAIL
  );
}

/** One of the two ways to take a listing on: a button and the first message of the chat it starts. */
export interface ListingAction {
  label: string;
  /** The button's marker class. */
  marker: string;
  message: string;
}

/** The two actions of a detail page, the primary one first. */
export function listingActions(listing: CatalogListing): [ListingAction, ListingAction] {
  if (listing.kind === "template") {
    return [
      { label: "Make it mine", marker: "new-tab-template-adopt", message: adoptTemplateMessage(listing.template) },
      {
        label: "Create a new workspace from this",
        marker: "new-tab-template-create-machine",
        message: createMachineFromTemplateMessage(listing.template),
      },
    ];
  }
  return [
    { label: "Add to this workspace", marker: "new-tab-app-install", message: installAppMessage(listing.app) },
    {
      label: "Create a new workspace with this",
      marker: "new-tab-app-create-workspace",
      message: createWorkspaceWithAppMessage(listing.app),
    },
  ];
}

/** A listing's write-up: a template's paragraphs, falling back to its description; an app has only a description. */
export function listingParagraphs(listing: CatalogListing): string[] {
  if (listing.kind === "app") return listing.app.description === "" ? [] : [listing.app.description];
  const paragraphs = writeUpParagraphs(listing.template.what_it_is);
  return paragraphs.length > 0 ? paragraphs : [listing.template.description];
}
