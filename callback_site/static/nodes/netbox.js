const netboxButton = document.getElementById("node-netbox-read");
const netboxStatus = document.getElementById("node-netbox-status");
const netboxMatches = document.getElementById("node-netbox-matches");
const factsStatus = document.getElementById("node-facts-status");
const factsList = document.getElementById("node-facts");
let netboxRequestId = 0;
let factsRequestId = 0;

const FACT_LABELS = [
  ["os", "OS"], ["kernel", "Kernel"], ["architecture", "Architecture"], ["vendor", "Vendor"],
  ["model", "Model"], ["serial", "Serial"], ["memory_gib", "Memory (GiB)"], ["nvme", "NVMe"],
];

function addFact(label, value, observedAt) {
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = String(value);
  if (observedAt) detail.title = `Observed ${observedAt}`;
  factsList.append(term, detail);
}

async function loadNodeFacts() {
  if (!factsList) return;
  const requestId = ++factsRequestId;
  factsList.replaceChildren();
  const node = provisionNode.value;
  if (!node) {
    factsStatus.textContent = "Select a node to see its collected facts.";
    return;
  }
  factsStatus.textContent = `Loading collected facts for ${node}...`;
  try {
    const response = await fetchJsonWithTimeout(`/api/nodes/facts?node=${encodeURIComponent(node)}`, {cache: "no-store"});
    const data = await response.json();
    if (requestId !== factsRequestId) return;
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
    const collected = data.collected;
    if (!collected) {
      factsStatus.textContent = `Nothing collected for ${node} yet. Run Remote Inventory or Block Devices on the Node Terminal page.`;
      return;
    }
    const facts = collected.facts || {};
    const observed = collected.observed_at || {};
    for (const [key, label] of FACT_LABELS) {
      if (facts[key] !== undefined && facts[key] !== "") addFact(label, facts[key], observed[key]);
    }
    for (const iface of facts.interfaces || []) {
      const parts = [iface.up ? "up" : "down", iface.mac, ...(iface.addresses || [])].filter(Boolean);
      addFact(`Interface ${iface.name}`, parts.join(" · "), observed.interfaces);
    }
    for (const disk of facts.disks || []) {
      const parts = [disk.model, disk.size, disk.tran, disk.serial && `serial ${disk.serial}`].filter(Boolean);
      addFact(`Disk ${disk.name}`, parts.join(" · "), observed.disks);
    }
    factsStatus.textContent = `Last updated ${collected.updated_at} by ${collected.last_check || "a terminal task"}. ${netboxSyncText(data.netbox_sync)}`;
  } catch (error) {
    if (requestId === factsRequestId) factsStatus.textContent = `Could not load collected facts: ${error.message || error}`;
  }
}

function netboxSyncText(sync) {
  if (!sync?.enabled) return "Automatic NetBox sync is off; run scripts/netbox.sh import-nodes to copy these in.";
  if (!sync.owner) return "Snapshots are published, but NETBOX_SYNC_OWNER is unset, so nothing is imported.";
  if (sync.error) return `Could not publish the NetBox snapshot: ${sync.error}`;
  return `Synced to NetBox automatically as ${sync.owner} (fill-only)${sync.published_at ? `; snapshot ${sync.published_at}` : ""}.`;
}

function resetNodeNetBox() {
  loadNodeFacts();
  if (!netboxButton) return;
  netboxRequestId += 1;
  netboxButton.disabled = false;
  netboxStatus.textContent = "Select a node, then run a lookup.";
  netboxMatches.replaceChildren();
}

function netboxPlacementText(match) {
  if (!match.rack) return "";
  const where = [match.rack, match.position, match.face && match.position ? match.face.toLowerCase() : ""]
    .filter(Boolean).join(" ");
  const parts = [`🗄️ ${where}${match.position ? "" : " (no position set)"}`];
  const reservations = match.reservations;
  if (reservations && !reservations.available) {
    parts.push("rack reservations not readable with this token");
  } else if (reservations?.items?.length) {
    const listed = reservations.items.map((r) => [r.units, r.description].filter(Boolean).join(" ")).join("; ");
    parts.push(`reserved: ${listed}${reservations.truncated ? "; more in NetBox" : ""}`);
  }
  return parts.join(" · ");
}

netboxButton?.addEventListener("click", async () => {
  resetNodeNetBox();
  const node = provisionNode.value;
  if (!node) {
    netboxStatus.textContent = "Select a node first.";
    return;
  }
  const requestId = netboxRequestId;
  netboxButton.disabled = true;
  netboxStatus.textContent = `Looking up ${node} in NetBox...`;
  try {
    const response = await fetchJsonWithTimeout(`/api/nodes/netbox?node=${encodeURIComponent(node)}`, {cache: "no-store"});
    const data = await response.json();
    if (requestId !== netboxRequestId) return;
    if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
    for (const match of data.matches) {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = match.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `${match.name} (${match.kind})`;
      const details = [match.status, match.site, match.primary_ip].filter(Boolean).join(" / ");
      item.append(link);
      if (details) item.append(` - ${details}`);
      const placement = netboxPlacementText(match);
      if (placement) {
        const line = document.createElement("div");
        line.className = "segment-hint";
        line.textContent = placement;
        item.append(line);
      }
      netboxMatches.append(item);
    }
    netboxStatus.textContent = data.truncated
      ? "Only the first page is shown. Open NetBox to check for more matches."
      : data.matches.length ? `${data.matches.length} match(es) for ${node}.` : `No NetBox match for ${node}.`;
  } catch (error) {
    if (requestId === netboxRequestId) netboxStatus.textContent = `NetBox lookup failed: ${error.message || error}`;
  } finally {
    if (requestId === netboxRequestId) netboxButton.disabled = false;
  }
});
