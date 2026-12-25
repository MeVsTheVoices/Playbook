// Plain command output (system tools, kubectl tables, journals, Ansible) for highlight.js.
// Colors follow the SD job log: problems red, healthy states green, transient states amber.
export default function terminal() {
  return {
    name: "Terminal output",
    case_insensitive: false,
    contains: [
      { scope: "section", match: /^(=== .+ ===|-{3,}|PLAY \[.*|TASK \[.*|PLAY RECAP.*)$/m },
      {
        scope: "deletion",
        match: /\b(failed|FAILED|failure|fatal|FATAL|error|errors|Error|ERROR|ERR|unreachable|UNREACHABLE|denied|refused|NotReady|CrashLoopBackOff|ImagePullBackOff|ErrImagePull|OOMKilled|Evicted|inactive|DOWN|LOWERLAYERDOWN|not found|timed out|No such file or directory)\b/,
      },
      {
        scope: "warning",
        match: /\b(warning|WARNING|warn|WARN|degraded|Pending|ContainerCreating|Terminating|Unknown|UNKNOWN|activating|deactivating|starting|changed|skipping|skipped|DEPRECATION)\b/,
      },
      { scope: "warning", match: /<redacted>/ },
      {
        scope: "addition",
        match: /\b(active|running|Running|Ready|Completed|Succeeded|Bound|Healthy|done|enabled|UP|ok|OK|true|True|success|passed)\b/,
      },
      { scope: "string", begin: /"/, end: /"/, contains: [{ match: /\\./ }] },
      { scope: "symbol", match: /\b[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}\b/ },
      { scope: "meta", match: /\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b|\b\d{2}:\d{2}:\d{2}\b/ },
      { scope: "number", match: /\b\d{1,3}(?:\.\d{1,3}){3}(?:\/\d{1,2})?(?::\d+)?\b/ },
      { scope: "number", match: /(?<![\w:.])[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}(?:\/\d{1,3})?(?![\w:])/ },
      { scope: "attr", match: /^\s*[A-Za-z][\w .()/-]*?:(?=\s|$)/m },
      { scope: "attr", match: /^[A-Z][A-Z0-9_]*(?==)/m },
      { scope: "built_in", match: /\b[\w@.:-]+\.(?:service|socket|timer|mount|target|slice|scope|device)\b/ },
      { scope: "link", match: /(?<![\w.~-])\/[\w.@~+:-]+(?:\/[\w.@~+:-]*)*/ },
      { scope: "number", match: /\b\d+(?:\.\d+)?(?:[KMGTP]i?B?\b|%|ms\b|s\b)/ },
    ],
  };
}
