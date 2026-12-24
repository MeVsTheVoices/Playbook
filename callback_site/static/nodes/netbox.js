const netboxButton = document.getElementById("node-netbox-read");
const netboxStatus = document.getElementById("node-netbox-status");
const netboxMatches = document.getElementById("node-netbox-matches");
let netboxRequestId = 0;

function resetNodeNetBox() {
  if (!netboxButton) return;
  netboxRequestId += 1;
  netboxButton.disabled = false;
  netboxStatus.textContent = "Select a node, then run a lookup.";
  netboxMatches.replaceChildren();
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
