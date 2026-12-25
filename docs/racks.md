# Racks

Playbook no longer assumes that every node lives in one rack. The portal keeps
a small **rack registry**: the racks you own, one optional default, and the
rack each node was put in. Nothing else (site, location, rack units) is tracked
yet; those can come later, or from [NetBox](netbox.md).

## Concepts

| Term | Meaning |
| --- | --- |
| **Rack** | A name (1–64 letters, digits, spaces or `. _ ( ) -`) and an optional **hostname prefix** such as `lab-a-`. Names are unique, ignoring case. At most 100 racks. |
| **Default rack** | The rack preselected when you create a node. Optional. |
| **Assignment** | An explicit choice for one node: a rack name, or *Not racked*. |
| **Lab Identity** | The old single "rack name" setting. It is no longer a rack; it remains the label the Tailscale ACL planner (`/tailscale-acl`) uses, and it seeds the first rack (below). |

### Which rack is a node in?

```mermaid
flowchart TD
    Node["Node"] --> Assigned{"Has an<br/>assignment?"}
    Assigned -->|"a rack"| Rack["That rack"]
    Assigned -->|"Not racked"| None["Not racked"]
    Assigned -->|no| Prefix{"Name starts with a<br/>rack's hostname prefix?"}
    Prefix -->|"yes; longest wins"| PrefixRack["The rack with<br/>that prefix"]
    Prefix -->|no| None
```

1. If the node has an **assignment**, that wins. *Not racked* is an assignment
   too, so it overrides prefix matching.
2. Otherwise the node is in the rack whose **hostname prefix** its name starts
   with. When several prefixes match, the longest wins (`lab-a-top-` beats
   `lab-a-`). Matching ignores case.
3. Otherwise it is not racked.

Node Ops shows the result under each node name (🗄️). When the rack came from a
prefix rather than an assignment, hovering the badge says so. A node's FQDN
and short name are treated as the same node.

## Managing racks

Open **Settings > Racks**. Each row has a name, a hostname prefix, a *Default*
radio and *Remove*; **Add Rack** appends a row and **Save Racks** stores the
whole list at once.

- **Rename** a rack by editing its name in place. Nodes assigned to it, and
  the default, follow the new name.
- **Remove** a rack and its assignments are dropped; those nodes fall back to
  prefix matching (and so may land in another rack, or none).
- **Prefixes** are lowercased and reduced to letters, digits and `-`.
  A rack without a prefix is only ever reached by assignment.

## Choosing a rack for a node

- **SD/USB preparation** (home page): the **Rack** field sits above
  *Hostname*. The default rack is preselected. Changing the rack swaps the old
  rack's prefix in the hostname for the new one and updates the hint. The
  choice is recorded when the job is started.
- **Node Ops > Add Node Manually**: the **Rack** field follows *Group*.
  Editing an existing manual node shows its current rack.
- Choose **Not racked** for desk machines, routers on a shelf, and the like.

Deleting a manual node forgets its assignment. **Settings > Reset Node Ops State** clears
all assignments but keeps the rack list.

## API

All endpoints are on the signed-in dashboard listener and need the session's
CSRF token for writes, like the rest of the portal.

| Request | Body | Result |
| --- | --- | --- |
| `GET /api/racks` | | `{"ok": true, "racks": [{"name", "hostname_prefix"}], "default": "..."}` |
| `PUT /api/racks` | `{"racks": [{"name", "hostname_prefix", "previous_name"?}], "default": "..."}` | Replaces the list. `previous_name` marks a rename. |
| `PUT /api/nodes/<name>/rack` | `{"rack": "Rack A"}` · `{"rack": ""}` · `{"rack": null}` | Assign to a rack · mark *Not racked* · drop the assignment and use prefix matching. Returns the node's resulting `rack` and `rack_source` (`assigned`, `hostname` or empty). |
| `POST /api/sd/prepare`, `POST /api/nodes/manual-nodes` | `"rack"` field, same values | Records the node's rack at creation. Omitting it leaves the node to prefix matching. |

An unknown rack name is rejected with `400`. Node inventory responses carry
`rack` and `rack_source` on every node.

## Storage and upgrades

The registry is `racks.json` in the portal's data directory (`/data` in the
container, so it lives in the `callback-site-data` volume):

```json
{
  "racks": [{"name": "Rack A", "hostname_prefix": "rack-a-"}],
  "default": "Rack A",
  "nodes": {"rack-a-node-1": "Rack A", "desk-pc": ""}
}
```

Node keys are lowercased. Writes are atomic. Back the file up with the rest of
the data volume.

On the first read after upgrading, when `racks.json` does not exist yet, the
registry is seeded from the Lab Identity: one rack with that name, the prefix
`<name>-`, set as default. Existing nodes therefore keep the rack they
implicitly had, and nothing is written until you save racks or assign a node.

If `racks.json` is corrupt, Node Ops keeps working and shows nodes without
racks (a warning is logged), while rack edits and assignments fail with a
message to restore the file from a backup.

## NetBox

`scripts/netbox.sh import-nodes` places each newly created device in the
NetBox rack named exactly like its Playbook rack, creating the rack if needed.
Name Playbook racks the same as your NetBox racks to reuse them. Placement is
only applied when a device is created, so moves made in NetBox stick. See
[Importing Playbook nodes](netbox.md#importing-playbook-nodes).

---

[🏠 Repository README](../README.md) · [Operator guide](../callback_site/README.md) · [NetBox](netbox.md)
