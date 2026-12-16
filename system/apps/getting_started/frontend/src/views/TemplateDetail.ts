/**
 * What a Showcase app's pop-over says and does: what the template needs before it runs (read from the template
 * catalog's entry for its repository, when there is one), and the first message of the chat "Add to my
 * workspace" starts.
 */

import type { CatalogRequiredAccount, CatalogTemplate } from "../models/TemplateCatalog";
import type { ShowcaseApp } from "./showcaseApps";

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

/** The first message of the chat "Add to my workspace" starts: install the app, or adopt the template. */
export function addToWorkspaceMessage(app: Pick<ShowcaseApp, "kind" | "repositoryUrl">): string {
  switch (app.kind) {
    case "app":
      return `/install-app ${app.repositoryUrl}`;
    case "template":
      return `/use-template ${app.repositoryUrl}`;
  }
}

/** The repository URL as the page compares it: lowercased, without a trailing slash or ``.git``. */
export function normalizedRepositoryUrl(url: string): string {
  return url
    .trim()
    .toLowerCase()
    .replace(/\/+$/, "")
    .replace(/\.git$/, "");
}

/** What the template at ``repositoryUrl`` needs, read from the catalog's entry for it; empty when the catalog has
 *  none. */
export function requirementsForRepository(
  templates: readonly CatalogTemplate[],
  repositoryUrl: string,
): TemplateRequirement[] {
  if (repositoryUrl === "") return [];
  const wanted = normalizedRepositoryUrl(repositoryUrl);
  const template = templates.find((each) => normalizedRepositoryUrl(each.repository_url) === wanted);
  return template === undefined ? [] : templateRequirements(template);
}
