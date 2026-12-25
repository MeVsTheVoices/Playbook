const activityBanner = document.getElementById("activity-banner");
let lastActivityJob = null;
let activityRefreshPending = false;

function setActivityCard(name, tone, state, detail) {
  const card = document.getElementById(`activity-${name}-card`);
  card.classList.remove("waiting", "ok", "warn", "bad");
  card.classList.add(tone);
  document.getElementById(`activity-${name}-state`).textContent = state;
  document.getElementById(`activity-${name}-detail`).textContent = detail;
}

function activityJobRunning(job) {
  return job?.status === "queued" || job?.status === "running";
}

async function refreshSdActivity() {
  const unavailable = detail => {
    setActivityCard("sd", "warn", "⚠️ Unavailable", detail);
    return "unavailable";
  };
  const active = await fetchJsonSnapshot("/api/sd/jobs");
  if (!active.ok || !active.data.ok || !Array.isArray(active.data.jobs)) {
    return unavailable(active.data?.error || "Could not load active image jobs.");
  }
  let job = active.data.jobs[0];
  if (!job && activityJobRunning(lastActivityJob)) {
    const result = await fetchJsonSnapshot(`/api/sd/jobs/${encodeURIComponent(lastActivityJob.id)}`);
    if (result.status === 404) lastActivityJob = null;
    if (!result.ok || !result.data.ok || !result.data.job) {
      return unavailable(result.data?.error || "Could not load the last image job.");
    }
    job = result.data.job;
  }
  if (job) {
    if (typeof job.id !== "string" || !job.id || !["queued", "running", "completed", "failed"].includes(job.status)) {
      return unavailable("Image job status response was invalid.");
    }
    lastActivityJob = job;
  }

  if (activityJobRunning(lastActivityJob)) {
    const phase = deriveRunningPhase(lastActivityJob);
    const state = lastActivityJob.status === "queued" ? "⏳ Queued"
      : phase.key === "verifying" ? "🔍 Verifying" : "⏳ Cooking";
    setActivityCard("sd", "waiting", state, lastActivityJob.status === "queued" ? "Waiting for the write to start." : phase.hint);
    return "running";
  }
  if (lastActivityJob?.status === "completed") {
    setActivityCard("sd", "ok", "✅ Complete", "Image write finished.");
    return "done";
  }
  if (lastActivityJob?.status === "failed") {
    setActivityCard("sd", "bad", "🔥 Needs Fix", "The image write failed. See the Imager job log for details.");
    return "failed";
  }
  setActivityCard("sd", "waiting", "😴 Idle", "No SD write is running right now.");
  return "idle";
}

function formatActivityAge(receivedAt) {
  const ts = Date.parse(String(receivedAt || "").replace(" UTC", "Z").replace(" ", "T"));
  if (!Number.isFinite(ts)) return "time unknown";
  const seconds = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m ago`;
}

async function refreshCallbackActivity() {
  const {ok, data} = await fetchJsonSnapshot("/api/cloud-init/events");
  if (!ok || !Array.isArray(data.events)) {
    setActivityCard("callback", "warn", "⚠️ Unavailable", data?.error || "Could not refresh callbacks.");
    return false;
  }
  if (!data.events.length) {
    setActivityCard("callback", "waiting", "🫥 Quiet", "Waiting for nodes to check in.");
    return false;
  }
  const latest = data.events[0];
  if (!latest || typeof latest !== "object") {
    setActivityCard("callback", "warn", "⚠️ Unavailable", "Latest callback response was invalid.");
    return false;
  }
  const host = latest.hostname || latest.fqdn || "unknown-node";
  const stage = latest.stage || "phone_home";
  setActivityCard("callback", "ok", `📡 Last seen ${formatActivityAge(latest.received_at)}`, `${host} reported stage '${stage}'.`);
  return true;
}

async function refreshDeviceActivity() {
  const {ok, data} = await fetchJsonSnapshot("/api/sd/devices");
  if (!ok || !Array.isArray(data.errors) || data.errors.length || !Array.isArray(data.devices)) {
    setActivityCard("device", "warn", "⚠️ Unavailable", data?.errors?.[0] || data?.error || "Could not check removable devices.");
    return false;
  }
  const count = data.devices.length;
  setActivityCard("device", "ok", `🔌 Online (${count})`, count
    ? "Removable devices detected." : "No removable devices detected.");
  return true;
}

async function refreshActivityDock() {
  if (document.hidden || activityRefreshPending) return;
  activityRefreshPending = true;
  try {
    const [sd, callbacks, devices] = await Promise.all([
      refreshSdActivity(), refreshCallbackActivity(), refreshDeviceActivity(),
    ]);
    let tone = "waiting";
    let href = "/#sd-form";
    let message = "🌼 No image write is active. Open Imager to prepare a device.";
    if (sd === "running") {
      href = "/#job-log";
      message = "⏳ Image write in progress. Follow the job log in Imager.";
    } else if (sd === "failed" || sd === "unavailable") {
      tone = sd === "failed" ? "bad" : "warn";
      href = "/#job-log";
      message = "Image write status needs attention. Check the Imager job log.";
    } else if (callbacks) {
      tone = "ok";
      href = "/#callback-dashboard";
      message = "📡 Callback received. Open Imager to review the callback feed.";
    } else if (!devices) {
      tone = "warn";
      message = "🔌 Device discovery is unavailable. The dock will retry.";
    }
    activityBanner.className = `activity-banner ${tone}`;
    activityBanner.href = href;
    activityBanner.textContent = message;
  } finally {
    activityRefreshPending = false;
  }
}

async function refreshIntegrationActivity(card) {
  const stateEl = card.querySelector(".v");
  const detailEl = card.querySelector(".d");
  const show = (tone, state, detail) => {
    card.classList.remove("waiting", "ok", "warn", "bad");
    card.classList.add(tone);
    if (stateEl.textContent !== state) stateEl.textContent = state;
    if (detailEl.textContent !== detail) detailEl.textContent = detail;
  };
  try {
    const response = await fetch(card.dataset.activityStatusUrl, { signal: AbortSignal.timeout(10000) });
    if (!response.ok) throw new Error(`Status check returned HTTP ${response.status}`);
    const { available, state, detail } = await response.json();
    if (typeof available !== "boolean" || typeof state !== "string" || typeof detail !== "string") {
      throw new Error("Unexpected integration status");
    }
    show(available ? "ok" : "warn", state, detail);
  } catch {
    show("warn", "Status unknown", "Could not check the integration. Retrying shortly.");
  }
}

for (const card of document.querySelectorAll("[data-activity-status-url]")) {
  const poll = async () => {
    await refreshIntegrationActivity(card);
    setTimeout(poll, 30000);
  };
  poll();
}

refreshActivityDock();
setInterval(refreshActivityDock, 5000);
document.addEventListener("visibilitychange", refreshActivityDock);
