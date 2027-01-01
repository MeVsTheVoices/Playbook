(() => {
  const element = (name) => document.getElementById(`tailnet-api-${name}`);
  const statusList = element("status");
  if (!statusList) return;
  let busy = false;
  let openedFor = null;
  const panels = [element("live"), element("setup")];

  // Only one panel open at a time; native via the shared details name, this covers older browsers.
  panels.forEach((panel) => panel.addEventListener("toggle", () => {
    if (panel.open) panels.forEach((other) => { if (other !== panel) other.open = false; });
  }));

  // Live checks when they come back, otherwise setup; re-chosen only when that answer changes,
  // so the 30-second refresh never undoes a panel the user opened.
  function choosePanel(hasLive) {
    if (openedFor === hasLive) return;
    openedFor = hasLive;
    (hasLive ? element("live") : element("setup")).open = true;
  }

  function row(label, value) {
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    if (value instanceof Node) dd.append(value);
    else dd.textContent = value;
    return [dt, dd];
  }

  function code(text) {
    const el = document.createElement("code");
    el.textContent = text;
    return el;
  }

  function since(iso) {
    const seconds = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (!Number.isFinite(seconds)) return "";
    if (seconds < 120) return `${Math.round(seconds)}s`;
    if (seconds < 7200) return `${Math.round(seconds / 60)}m`;
    if (seconds < 172800) return `${Math.round(seconds / 3600)}h`;
    return `${Math.round(seconds / 86400)}d`;
  }

  function check(state, label, detail) {
    const item = document.createElement("li");
    const chip = document.createElement("span");
    chip.className = `chip ${{ ok: "completed", warn: "running", bad: "failed" }[state] || ""}`;
    chip.textContent = { ok: "OK", warn: "Wait", bad: "Fail" }[state] || "Info";
    const name = document.createElement("strong");
    name.textContent = label;
    const text = document.createElement("span");
    text.textContent = detail;
    item.append(chip, name, text);
    return item;
  }

  function detailCheck(state, label, summary, fullDetail) {
    const item = document.createElement("li");
    const chip = document.createElement("span");
    chip.className = `chip ${{ ok: "completed", warn: "running", bad: "failed" }[state] || ""}`;
    chip.textContent = { ok: "OK", warn: "Wait", bad: "Fail" }[state] || "Info";
    const name = document.createElement("strong");
    name.textContent = label;
    const detail = document.createElement("details");
    detail.className = "tailnet-live-detail";
    const summaryEl = document.createElement("summary");
    summaryEl.textContent = summary;
    detail.append(summaryEl);
    if (fullDetail) {
      const full = document.createElement("span");
      full.className = "tailnet-live-detail-full";
      full.textContent = fullDetail;
      detail.append(full);
    }
    item.append(chip, name, detail);
    return item;
  }

  function networkCheck(state, nodes) {
    const item = document.createElement("li");
    const chip = document.createElement("span");
    chip.className = `chip ${{ ok: "completed", warn: "running", bad: "failed" }[state] || ""}`;
    chip.textContent = { ok: "OK", warn: "Wait", bad: "Fail" }[state] || "Info";
    const name = document.createElement("strong");
    name.textContent = "Flannel addresses";
    const detail = document.createElement("details");
    detail.className = "tailnet-network-detail";
    const summary = document.createElement("summary");
    summary.textContent = nodes.length ? `${nodes.length} node${nodes.length === 1 ? "" : "s"} with Flannel addresses` : "no Flannel addresses reported";
    detail.append(summary);
    if (nodes.length) {
      const full = document.createElement("span");
      full.className = "tailnet-network-full";
      full.textContent = nodes.join(" · ");
      detail.append(full);
    }
    item.append(chip, name, detail);
    return item;
  }

  function renderLive(live, hostname, reason) {
    choosePanel(!!live);
    if (!live) {
      element("verdict").textContent = reason;
      element("verdict").className = "tailnet-api-verdict";
      element("checked").textContent = "";
      element("checks").replaceChildren();
      return;
    }
    const verdict = element("verdict");
    verdict.textContent = live.verdict;
    verdict.className = `tailnet-api-verdict chip ${live.healthy ? "completed" : "failed"}`;
    element("checked").textContent = live.checked_at ? `· checked ${new Date(live.checked_at).toLocaleTimeString()}` : "";
    element("try").textContent = `tailscale configure kubeconfig ${hostname || "<hostname>"}`;
    const { pod = {}, tailnet = {}, logs = {}, network = {} } = live;
    const items = [];
    items.push(pod.found
      ? detailCheck(
          pod.ready ? "ok" : "bad",
          "Pod",
          `${pod.phase || "unknown"}${pod.started_at ? ` · up ${since(pod.started_at)}` : ""} · ${pod.restarts || 0} restart${pod.restarts === 1 ? "" : "s"}`,
          `${pod.name} on ${pod.node || "?"} · ${pod.phase}${pod.started_at ? ` · up ${since(pod.started_at)}` : ""} · ${pod.restarts || 0} restart${pod.restarts === 1 ? "" : "s"}`
        )
      : check("bad", "Pod", "no operator pod found"));
    items.push(tailnet.logged_in
      ? detailCheck(
          "ok",
          "Tailnet",
          `joined · node ${tailnet.node_id || "unknown"}`,
          `joined as ${tailnet.name}${tailnet.node_id ? ` (node ${tailnet.node_id})` : ""}`
        )
      : check("bad", "Tailnet", "not logged in; check the OAuth client and tag:k8s-operator"));
    items.push(check(tailnet.certificate ? "ok" : "warn", "TLS certificate",
      tailnet.certificate ? "issued" : "not issued yet; it is fetched on the first kubectl request"));
    const logState = !logs.startup_complete ? "warn" : (logs.dns_timeouts || logs.recent_errors) ? "bad" : "ok";
    const logParts = [logs.startup_complete ? "startup complete" : "still starting"];
    if (logs.proxy_listening) logParts.push("API proxy listening on :443");
    if (logs.dns_timeouts) logParts.push(`${logs.dns_timeouts} DNS/API timeouts`);
    if (logs.recent_errors) logParts.push(`${logs.recent_errors} recent errors, last: ${logs.last_error}`);
    items.push(check(logState, "Operator logs", logParts.join(" · ")));
    const nodes = (network.nodes || []).filter((row) => row.address).map((row) => `${row.node} ${row.address}${row.tailscale ? "" : " (not Tailscale)"}`);
    items.push(networkCheck(network.ok ? "ok" : "", nodes));
    element("checks").replaceChildren(...items);
  }

  function render(status) {
    const rows = [];
    if (status.error) {
      rows.push(row("Status", `unavailable: ${status.error}`));
    } else if (!status.installed) {
      rows.push(row("Status", "operator not installed"));
    } else {
      const ready = `${status.ready_replicas}/${status.replicas || 1} ready`;
      rows.push(row("Status", ready));
      if (status.image) rows.push(row("Operator image", code(status.image)));
      const mode = status.proxy_mode || "unknown";
      rows.push(row("API proxy", ["auth", "noauth"].includes(mode) ? `${mode} mode` : mode));
      if (status.hostname_taken) {
        rows.push(row("⚠️ Hostname", `${status.hostname} was taken on the tailnet (another cluster's operator?), so this one joined as ${status.tailnet_hostname}. Pick a unique hostname per cluster and upgrade.`));
      }
      if (status.proxy_url) rows.push(row("Proxy URL", code(status.proxy_url)));
      if (status.kubeconfig_command) rows.push(row("Connect", code(status.kubeconfig_command)));
    }
    rows.push(row("Read-only binding", status.readers_binding ? "tailnet-readers → view" : "not created"));
    statusList.replaceChildren(...rows.flat());
    const reason = status.error ? "Cluster unavailable, so there is nothing to check." : "Operator not found in the tailscale namespace.";
    renderLive(status.installed && !status.error ? status.live : null, status.tailnet_hostname || status.hostname, reason);
  }

  async function refresh() {
    if (busy) return;
    busy = true;
    element("refresh").disabled = true;
    try {
      const response = await fetch("/api/kubernetes/tailscale-operator");
      if (!response.ok) throw new Error(`Operator check failed (${response.status}).`);
      const data = await response.json();
      render(data.status);
      element("message").textContent = "";
    } catch (error) {
      element("message").textContent = error.message;
    } finally {
      busy = false;
      element("refresh").disabled = false;
    }
  }

  element("refresh").addEventListener("click", refresh);
  refresh();
  setInterval(() => {
    if (!busy && !document.hidden) refresh();
  }, 30000);
})();
