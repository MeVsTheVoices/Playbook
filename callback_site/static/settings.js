const body = document.body;
const toggleBtn = document.getElementById("sidebar-toggle");
const statusBox = document.getElementById("settings-status");
const resetNodeOpsBtn = document.getElementById("reset-node-ops");
const clearCallbackBtn = document.getElementById("clear-callback-backlog");
const callbackClearStatus = document.getElementById("callback-clear-status");
const clearImageCacheBtn = document.getElementById("clear-image-cache");
const clearImagePartialsBtn = document.getElementById("clear-image-partials");
const imageCacheClearStatus = document.getElementById("image-cache-clear-status");
const rackNameInput = document.getElementById("rack-name");
const saveRackNameBtn = document.getElementById("save-rack-name");
const rackStatus = document.getElementById("rack-status");
const checkCatalogHealthBtn = document.getElementById("check-catalog-health");
const catalogHealthStatus = document.getElementById("catalog-health-status");
const enableVerboseBtn = document.getElementById("enable-verbose-logging");
const disableVerboseBtn = document.getElementById("disable-verbose-logging");
const loggingStatus = document.getElementById("logging-status");
const loggingOutput = document.getElementById("logging-output");
const refreshDataPipelinesBtn = document.getElementById("refresh-data-pipelines");
const dataPipelinesStatus = document.getElementById("data-pipelines-status");
const dataPipelinesGrid = document.getElementById("data-pipelines-grid");
const archiveStatus = document.getElementById("archive-status");

function initSidebar() {
  const saved = localStorage.getItem("sidebar-collapsed");
  if (saved === "1") {
    body.classList.add("sidebar-collapsed");
  }
}

toggleBtn.addEventListener("click", () => {
  body.classList.toggle("sidebar-collapsed");
  localStorage.setItem("sidebar-collapsed", body.classList.contains("sidebar-collapsed") ? "1" : "0");
});

async function resetNodeOps() {
  if (resetNodeOpsBtn.disabled) return;
  const confirmed = window.confirm("Reset Node Ops state, named configurations, connection history and boot logs, and delete stored SSH key/certificate files? This cannot be undone.");
  if (!confirmed) {
    return;
  }

  resetNodeOpsBtn.disabled = true;
  statusBox.textContent = "Resetting node ops settings...";
  try {
    const res = await fetch("/api/settings/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scope: "node_ops" }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Reset failed.");
    statusBox.textContent = `Reset complete: ${JSON.stringify(data.reset, null, 2)}`;
  } catch (error) {
    statusBox.textContent = `Could not reset Node Ops: ${error.message}`;
  } finally {
    resetNodeOpsBtn.disabled = false;
  }
}

async function clearCallbackBacklog() {
  if (clearCallbackBtn.disabled) return;
  const confirmed = window.confirm("Clear all stored callback events, including archived nodes' events? This cannot be undone and does not restore archived nodes.");
  if (!confirmed) {
    return;
  }

  clearCallbackBtn.disabled = true;
  callbackClearStatus.textContent = "Clearing callback backlog...";
  try {
    const res = await fetch("/api/cloud-init/events/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Clear failed.");
    callbackClearStatus.textContent = `Cleared events: ${data.cleared}`;
  } catch (error) {
    callbackClearStatus.textContent = `Could not clear callback events: ${error.message}`;
  } finally {
    clearCallbackBtn.disabled = false;
  }
}

async function clearImageCache(mode) {
  if (clearImageCacheBtn.disabled || clearImagePartialsBtn.disabled) return;
  const description = mode === "partials" ? "partial image downloads" : "all cached images and partial downloads";
  if (!window.confirm(`Permanently delete ${description}? Catalog definitions and history are retained. This cannot be undone.`)) return;
  clearImageCacheBtn.disabled = true;
  clearImagePartialsBtn.disabled = true;
  imageCacheClearStatus.textContent = "Clearing image cache...";
  try {
    const response = await fetch("/api/sd/image-cache/clear", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({confirm: true, mode}),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || "Cache cleanup failed.");
    imageCacheClearStatus.textContent = `Deleted ${data.deleted_files} file(s); freed ${(data.freed_bytes / 1048576).toFixed(1)} MiB.`;
    catalogHealthStatus.textContent = "Cache changed. Check Catalog State to refresh availability.";
  } catch (error) {
    imageCacheClearStatus.textContent = `Could not clear image cache: ${error.message}`;
  } finally {
    clearImageCacheBtn.disabled = false;
    clearImagePartialsBtn.disabled = false;
  }
}

async function loadRackSettings() {
  rackStatus.textContent = "Loading lab settings...";
  const res = await fetch("/api/settings");
  const data = await res.json();
  if (!res.ok || !data.ok) {
    rackStatus.textContent = data.error || "Failed to load lab settings.";
    return;
  }
  const rackName = (data.settings || {}).rack_name || "homelab";
  const verboseEnabled = Boolean(data.settings && data.settings.verbose_logging);
  rackNameInput.value = rackName;
  rackStatus.textContent = `Current lab name: ${rackName}`;
  updateVerboseButtons(verboseEnabled);
  loggingStatus.textContent = verboseEnabled
    ? "Verbose logging is currently enabled."
    : "Verbose logging is currently disabled.";
}

function updateVerboseButtons(enabled) {
  enableVerboseBtn.disabled = Boolean(enabled);
  disableVerboseBtn.disabled = !enabled;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/\"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function renderModuleSyncCard(title, value, detail, state) {
  return `<article class="module-card ${escapeHtml(state)}"><p class="module-k">${escapeHtml(title)}</p><p class="module-v">${escapeHtml(value)}</p><p class="module-d">${escapeHtml(detail)}</p></article>`;
}

async function fetchJsonSnapshot(url) {
  try {
    const res = await fetch(url);
    const data = await res.json();
    return { ok: res.ok && Boolean(data), status: res.status, data };
  } catch (err) {
    return { ok: false, status: 0, data: { error: String(err && err.message ? err.message : err) } };
  }
}

function countPowerRestoreEvents(events) {
  return events.filter((event) => String(event.stage || "").trim().toLowerCase() === "power_restore").length;
}

async function refreshDataPipelinesSnapshot() {
  if (!refreshDataPipelinesBtn || !dataPipelinesStatus || !dataPipelinesGrid) {
    return;
  }

  dataPipelinesStatus.textContent = "Checking portal data...";
  const kubernetesEnabled = dataPipelinesGrid.dataset.kubernetes === "on";

  const [sotResp, imagesResp, catalogResp, profilesResp, eventsResp, k8sResp] = await Promise.all([
    fetchJsonSnapshot("/api/state/source-of-truth"),
    fetchJsonSnapshot("/api/sd/images"),
    fetchJsonSnapshot("/api/sd/image-catalog"),
    fetchJsonSnapshot("/api/sd/options-profiles"),
    fetchJsonSnapshot("/api/cloud-init/events"),
    kubernetesEnabled ? fetchJsonSnapshot("/api/kubernetes/summary") : null,
  ]);

  const sourceState = sotResp.ok && sotResp.data && sotResp.data.state ? sotResp.data.state : {};
  const sourceCounts = sourceState.counts || {};
  const sourceMonitor = sourceState.monitor || {};

  const imageEntries = imagesResp.ok && Array.isArray(imagesResp.data && imagesResp.data.entries)
    ? imagesResp.data.entries
    : [];
  const catalogEntries = catalogResp.ok && Array.isArray(catalogResp.data && catalogResp.data.entries)
    ? catalogResp.data.entries
    : [];
  const optionProfiles = profilesResp.ok && Array.isArray(profilesResp.data && profilesResp.data.profiles)
    ? profilesResp.data.profiles
    : [];
  const callbackEvents = eventsResp.ok && Array.isArray(eventsResp.data && eventsResp.data.events)
    ? eventsResp.data.events
    : [];
  const k8sSummary = k8sResp?.ok && k8sResp.data ? k8sResp.data : {};

  const powerRestoreEvents = countPowerRestoreEvents(callbackEvents);
  const certEvents = callbackEvents.filter((event) => Boolean(event.cert_present)).length;
  const nodeReportEvents = callbackEvents.filter((event) => Boolean(event.node_report_present)).length;
  const catalogPullRecords = imageEntries.filter((entry) => String(entry.source || "").trim() === "catalog_pull").length;
  const assignedNodeCloudInit = Object.keys(sourceMonitor.node_cloud_init || {}).length;
  const cloudInitTemplateCount = Array.isArray(sourceMonitor.cloud_init_options) ? sourceMonitor.cloud_init_options.length : 0;
  const availableCatalog = Number(sourceCounts.catalog_available || 0);
  const totalCatalog = Number(sourceCounts.catalog_entries || catalogEntries.length || 0);

  const cards = [
    renderModuleSyncCard(
      "Source Of Truth",
      `${Number(sourceCounts.nodes_in_monitor || 0)}/${Number(sourceCounts.nodes_in_node_ops || 0)}`,
      "monitor/node-ops node counts in unified state",
      sotResp.ok ? "ok" : "warn"
    ),
    renderModuleSyncCard(
      "Callback Signals",
      `${callbackEvents.length}`,
      `${powerRestoreEvents} power_restore, ${certEvents} cert, ${nodeReportEvents} node-report`,
      callbackEvents.length > 0 ? "ok" : "warn"
    ),
    renderModuleSyncCard(
      "Cloud-Init Templates",
      String(optionProfiles.length),
      `${cloudInitTemplateCount} option defs, ${assignedNodeCloudInit} node assignments`,
      optionProfiles.length > 0 ? "ok" : "warn"
    ),
    renderModuleSyncCard(
      "Image Pull Records",
      String(imageEntries.length),
      `${catalogPullRecords} records from catalog-pull jobs`,
      imageEntries.length > 0 ? "ok" : "warn"
    ),
    renderModuleSyncCard(
      "Catalog Cache",
      `${availableCatalog}/${totalCatalog}`,
      "catalog entries marked locally available",
      availableCatalog > 0 ? "ok" : "warn"
    ),
    ...(kubernetesEnabled ? [renderModuleSyncCard(
      "Kubernetes Jobs",
      k8sSummary.available ? `${Number(k8sSummary.jobs_running || 0)}/${Number(k8sSummary.jobs_total || 0)}` : "Unavailable",
      k8sSummary.available ? "running/total jobs" : "Check the cluster connection on the Kubernetes dashboard",
      k8sSummary.available ? "ok" : "warn"
    )] : []),
  ];

  dataPipelinesGrid.innerHTML = cards.join("");

  const failed = [sotResp, imagesResp, catalogResp, profilesResp, eventsResp, k8sResp].filter((resp) => resp && !resp.ok).length;
  const now = new Date();
  if (failed > 0) {
    dataPipelinesStatus.textContent = `Snapshot refreshed with ${failed} endpoint warning${failed === 1 ? "" : "s"} at ${now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}.`;
  } else {
    dataPipelinesStatus.textContent = `Snapshot refreshed at ${now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}.`;
  }
}

async function saveRackSettings() {
  const rackName = rackNameInput.value.trim();
  if (!rackName) {
    rackStatus.textContent = "Lab name cannot be empty.";
    return;
  }

  rackStatus.textContent = "Saving lab name...";
  const res = await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rack_name: rackName }),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    rackStatus.textContent = data.error || "Failed to save lab name.";
    return;
  }
  rackNameInput.value = (data.settings || {}).rack_name || rackName;
  rackStatus.textContent = `Saved lab name: ${rackNameInput.value}`;
}

async function checkCatalogHealth() {
  catalogHealthStatus.textContent = "Checking catalog...";
  const res = await fetch("/api/sd/catalog");
  const data = await res.json();
  if (!res.ok || !data.ok) {
    catalogHealthStatus.textContent = data.error || "Failed to check catalog state.";
    return;
  }

  const entries = Array.isArray(data.entries) ? data.entries : [];
  const downloadable = entries.filter((entry) => String(entry.image_url || "").trim());
  const available = entries.filter((entry) => Boolean(entry.local_available));
  const missingUrl = entries.filter((entry) => !String(entry.image_url || "").trim());
  const sampleDownloadable = downloadable.slice(0, 5).map((entry) => entry.id).join(", ") || "(none)";

  catalogHealthStatus.textContent = [
    `Total entries: ${entries.length}`,
    `Downloadable entries: ${downloadable.length}`,
    `Available in cache/history: ${available.length}`,
    `Manual URL required: ${missingUrl.length}`,
    `Sample downloadable IDs: ${sampleDownloadable}`,
  ].join("\n");
}

async function toggleVerboseLogging(enable) {
  const res = await fetch("/api/logging/verbose", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enable }),
  });
  const data = await res.json();
  updateVerboseButtons(Boolean(data.verbose_logging));
  loggingStatus.textContent = data.message || (data.ok ? "Updated." : "Error.");
}

async function viewRecentLogs() {
  const res = await fetch("/api/logging/tail?lines=100");
  const data = await res.json();
  if (!data.ok) {
    loggingStatus.textContent = "Failed to load logs.";
    return;
  }
  loggingOutput.textContent = data.lines.join("");
  loggingOutput.style.display = "block";
  loggingStatus.textContent = `Loaded from: ${data.log_file}`;
}

async function refreshArchivedNodes() {
  archiveStatus.textContent = "Loading archived nodes...";
  try {
    const res = await fetch("/api/nodes/archive");
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Could not load archive.");
    const list = document.getElementById("archived-node-list");
    list.replaceChildren();
    for (const node of data.nodes) {
      const card = document.createElement("article");
      card.className = "module-card";
      const title = document.createElement("h3");
      title.textContent = node.name;
      const note = document.createElement("p");
      note.className = "note";
      note.textContent = `Archived ${new Date(node.archived_at).toLocaleString()} · history retained`;
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "primary";
      restore.textContent = "Restore node";
      restore.addEventListener("click", async () => {
        restore.disabled = true;
        try {
          const response = await fetch(`/api/nodes/${encodeURIComponent(node.name)}/archive`, {
            method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({archived: false}),
          });
          const result = await response.json();
          if (!response.ok || !result.ok) throw new Error(result.error || "Restore failed.");
          await refreshArchivedNodes();
        } catch (error) {
          archiveStatus.textContent = `Could not restore node: ${error.message}`;
          restore.disabled = false;
        }
      });
      card.append(title, note, restore);
      list.append(card);
    }
    archiveStatus.textContent = data.nodes.length ? `${data.nodes.length} archived node(s). Restore returns their saved history to active views.` : "No archived nodes. Archive a node from its newest callback card.";
  } catch (err) {
    archiveStatus.textContent = `Could not load archive: ${err.message}`;
  }
}

resetNodeOpsBtn.addEventListener("click", resetNodeOps);
clearCallbackBtn.addEventListener("click", clearCallbackBacklog);
clearImageCacheBtn.addEventListener("click", () => clearImageCache("all"));
clearImagePartialsBtn.addEventListener("click", () => clearImageCache("partials"));
saveRackNameBtn.addEventListener("click", saveRackSettings);
checkCatalogHealthBtn.addEventListener("click", checkCatalogHealth);
enableVerboseBtn.addEventListener("click", () => toggleVerboseLogging(true));
disableVerboseBtn.addEventListener("click", () => toggleVerboseLogging(false));
document.getElementById("view-recent-logs").addEventListener("click", viewRecentLogs);
if (refreshDataPipelinesBtn) {
  refreshDataPipelinesBtn.addEventListener("click", refreshDataPipelinesSnapshot);
}
document.getElementById("refresh-archived-nodes").addEventListener("click", refreshArchivedNodes);

initSidebar();
loadRackSettings();
refreshArchivedNodes();
