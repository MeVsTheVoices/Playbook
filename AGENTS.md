# Agent guidance

## NetBox change documentation

NetBox is optional. Do not connect to or write to an instance just because the
repository has NetBox support, credentials, an MCP connection, or an
`NETBOX_SYNC_OWNER` configured. Use NetBox to document a task only when the
user explicitly asks for it or authorizes that workflow. Git commits and pull
requests remain the record for repository changes; NetBox is for the relevant
infrastructure and inventory context.

When the user authorizes NetBox documentation:

- Identify the existing object or objects that the change actually affects.
  Prefer a journal entry on the relevant object; do not alter inventory fields
  just to leave a note or invent an object to host one.
- Record a concise date, what changed, why, scope, and the related commit or
  pull request when available. Distinguish planned work from changes that were
  applied and verified; include validation and rollback details when useful.
- Use the intended NetBox operator account, preserve ownership and attribution,
  and leave unrelated manual fields alone. Never put credentials or other
  secrets in a journal entry.
- Do not change infrastructure merely to make its documentation match. If
  there is no suitable object or write access is unavailable, say so rather
  than claiming the change was recorded.

Keep the documentation clear and operationally useful, with the occasional
small, harmless bit of Playbook's established silliness. The rack may be
chaotic; its paperwork should not be.
