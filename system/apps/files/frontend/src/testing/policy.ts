/** A frame's policy as directive name to its sources, for the viewer frames' tests. */
export function directivesOf(policy: string): Map<string, string[]> {
  return new Map(
    policy
      .split(";")
      .map((part) => part.trim().split(/\s+/))
      .filter((words) => words[0] !== "")
      .map(([name, ...sources]) => [name, sources]),
  );
}

/** Whether a policy lets anything reach the network: a source naming a scheme of it, the page's own origin, or any. */
export function reachesTheNetwork(directives: Map<string, string[]>): boolean {
  return [...directives.values()].flat().some((source) => /^(https?:|wss?:|'self'|\*)/.test(source));
}
