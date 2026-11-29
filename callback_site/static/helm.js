(() => {
  const form = document.getElementById("helm-form");
  const element = (name) => document.getElementById(`helm-${name}`);
  let records = [];
  let examples = [];
  let bundled = [];
  let current = null;
  let dirty = false;
  let busy = false;
  const tailscaleFields = ["mode", "service", "hostname", "port", "proxy-class", "proxy-group", "tags"];

  function buttons() {
    const retired = current?.bundled === "servarr";
    element("save").disabled = busy || !current || retired;
    element("preview").disabled = busy || !current || dirty || retired;
    element("refresh-source").disabled = busy || !current || dirty || retired;
    element("release-status").disabled = busy || !current || dirty || retired;
    element("deploy").disabled = busy || !current || dirty || retired;
    element("dockerbot-token-save").disabled = busy || !current || dirty || retired;
    element("import").disabled = busy || !!current;
  }

  function show(record) {
    current = record;
    dirty = false;
    element("dockerbot-token").value = "";
    element("editor").hidden = !record;
    element("repository").value = record ? record.repository : "";
    element("chart-path").value = record ? record.chart_path : "";
    element("repository").readOnly = !!record;
    element("chart-path").readOnly = !!record;
    element("repository-fields").hidden = !!record?.bundled || element("selection").value.startsWith("bundled:");
    element("manifest").textContent = "Preview before deploying.";
    element("release-status-text").textContent = "";
    if (record) {
      for (const name of ["name", "release", "namespace", "values"]) element(name).value = record[name];
      const tailscale = record.tailscale || { mode: "off" };
      for (const name of tailscaleFields) element(`ts-${name}`).value = tailscale[name.replaceAll("-", "_")] || "";
      element("source").textContent = record.bundled
        ? `${record.chart_name} ${record.chart_version} · bundled snapshot ${record.commit}`
        : `${record.chart_name} ${record.chart_version} · ${record.chart_path} · pinned commit ${record.commit}`;
      element("guide").value = record.bundled === "servarr"
        ? "This Servarr configuration is retired. Manage the deployment in its new repository; existing cluster resources were not changed."
        : record.guide || "No setup guide was included with this chart. Consult the chart's upstream documentation.";
      element("dockerbot-token-panel").hidden = !(record.bundled === "dockerbot" ||
        ((record.repository || "").toLowerCase() === "https://github.com/mevsthevoices/playbook" && record.chart_path === "charts/dockerbot"));
      element("release-status").hidden = record.deploy_method === "kubectl";
      const submission = record.last_submission;
      element("submission").textContent = submission
        ? `Last submission: ${submission.status} · ${submission.context} (${submission.server}) · ${submission.namespace}/${submission.release} · saved revision ${submission.revision}${submission.error ? ` · ${submission.error}` : ""}`
        : "Not submitted to a cluster yet.";
    }
    buttons();
  }

  async function request(path, method = "GET", payload) {
    const response = await fetch(`/api/helm/configurations${path}`, {
      method, headers: { "Content-Type": "application/json" },
      ...(payload ? { body: JSON.stringify(payload) } : {}),
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || `Helm request failed (${response.status}).`);
    return data;
  }

  async function refresh(selected = "") {
    const data = await request("");
    records = data.configurations;
    examples = data.examples;
    bundled = data.bundled || [];
    const select = element("selection");
    select.replaceChildren(new Option("New configuration", ""));
    const bundledGroup = document.createElement("optgroup");
    bundledGroup.label = "Bundled charts";
    bundled.forEach((chart) => bundledGroup.append(new Option(chart.name, `bundled:${chart.id}`)));
    select.append(bundledGroup);
    const sampleGroup = document.createElement("optgroup");
    sampleGroup.label = "Included examples";
    examples.forEach((sample, index) => sampleGroup.append(new Option(sample.name, `example:${index}`)));
    select.append(sampleGroup);
    const savedGroup = document.createElement("optgroup");
    savedGroup.label = "Saved configurations";
    records.forEach((record) => savedGroup.append(new Option(`${record.name} (${record.namespace}/${record.release})`, record.id)));
    select.append(savedGroup);
    select.value = selected;
    show(records.find((record) => record.id === selected) || null);
  }

  async function operation(message, task) {
    busy = true;
    for (const control of form.elements) control.disabled = true;
    element("status").textContent = message;
    try {
      await task();
    } catch (error) {
      element("status").textContent = error.message;
    } finally {
      busy = false;
      for (const control of form.elements) control.disabled = false;
      buttons();
    }
  }

  element("selection").addEventListener("change", () => {
    if (element("selection").value) element("panel").open = true;
    show(records.find((record) => record.id === element("selection").value) || null);
    if (element("selection").value.startsWith("example:")) {
      const sample = examples[Number(element("selection").value.split(":")[1])];
      element("repository").value = sample.repository;
      element("chart-path").value = sample.chart_path;
    }
    element("status").textContent = current?.bundled === "servarr"
      ? "This Servarr configuration is retired; manage the deployment in its new repository."
      : element("selection").value.startsWith("bundled:")
        ? "Select Import defaults to create a configuration from this bundled chart." : "";
  });
  element("new").addEventListener("click", () => {
    element("panel").open = true;
    element("selection").value = "";
    show(null);
    element("status").textContent = "";
  });
  for (const name of ["name", "release", "namespace", "values", ...tailscaleFields.map((field) => `ts-${field}`)]) {
    element(name).addEventListener("input", () => {
      dirty = true;
      element("status").textContent = "Unsaved changes. Save before previewing or deploying.";
      buttons();
    });
  }
  form.addEventListener("submit", (event) => event.preventDefault());
  element("import").addEventListener("click", () => operation("Importing chart and default values...", async () => {
    const selection = element("selection").value;
    const payload = selection.startsWith("bundled:")
      ? { bundled: selection.slice("bundled:".length) }
      : { repository: element("repository").value, chart_path: element("chart-path").value };
    const data = await request("/import", "POST", payload);
    await refresh(data.configuration.id);
    element("status").textContent = "Defaults imported and configuration saved. No cluster changes made.";
  }));
  element("save").addEventListener("click", () => operation("Saving configuration...", async () => {
    const payload = { revision: current.revision };
    for (const name of ["name", "release", "namespace", "values"]) payload[name] = element(name).value;
    payload.tailscale = Object.fromEntries(tailscaleFields.map((name) => [name.replaceAll("-", "_"), element(`ts-${name}`).value]));
    const data = await request(`/${current.id}`, "PUT", payload);
    await refresh(data.configuration.id);
    element("status").textContent = "Configuration saved. No cluster changes made.";
  }));
  element("preview").addEventListener("click", () => operation("Rendering the saved configuration...", async () => {
    const data = await request(`/${current.id}/preview`, "POST", { revision: current.revision });
    element("manifest").textContent = data.manifest;
    element("manifest").closest("details").open = true;
    element("status").textContent = "Manifests rendered. No cluster changes made.";
  }));
  element("refresh-source").addEventListener("click", () => {
    if (!window.confirm("Refresh this configuration from the latest chart source? Saved values and release are kept. Preview and review changes before deploying; this does not change the cluster.")) return;
    operation("Refreshing chart source and pinned dependencies...", async () => {
      const data = await request(`/${current.id}/refresh-source`, "POST", { revision: current.revision, confirm: true });
      await refresh(data.configuration.id);
      element("status").textContent = "Chart source refreshed. Values were preserved; preview and review before deploying.";
    });
  });
  element("release-status").addEventListener("click", () => operation("Checking the Helm release...", async () => {
    const data = await request(`/${current.id}/status`, "POST", { revision: current.revision });
    const status = data.status;
    element("release-status-text").textContent = `Live release: ${status.status} · ${status.namespace}/${status.release} · Helm revision ${status.helm_revision}${status.description ? ` · ${status.description}` : ""}`;
    element("status").textContent = "Live Helm release status checked. No cluster changes made.";
  }));
  element("dockerbot-token-save").addEventListener("click", () => {
    if (!window.confirm(`Create or update the Dockerbot Secret in ${current.namespace} on the configured cluster?`)) return;
    operation("Writing the Secret to Kubernetes...", async () => {
      try {
        await request(`/${current.id}/dockerbot-token`, "POST", {
          revision: current.revision, confirm: true, token: element("dockerbot-token").value,
        });
        element("status").textContent = "Secret updated. Restart an existing bot pod to use the new token.";
      } finally {
        element("dockerbot-token").value = "";
      }
    });
  });
  element("deploy").addEventListener("click", () => {
    if (!window.confirm(`Deploy / upgrade the Helm release: ${current.release} in ${current.namespace} on the configured cluster? This may create or change resources and run chart hooks.`)) return;
    operation("Submitting saved configuration (may take up to two minutes)...", async () => {
      const id = current.id;
      try {
        await request(`/${id}/deploy`, "POST", { revision: current.revision, confirm: true });
      } finally {
        await refresh(id);
      }
      element("status").textContent = "Helm release deployed. Configuration and submitted values retained.";
      loadKubernetesSummary();
    });
  });
  operation("Loading Helm configurations...", async () => {
    await refresh();
    element("status").textContent = "Select an example or enter a GitHub repository to start.";
  });
  fetch("/api/kubernetes/tailscale-operator")
    .then(async (response) => {
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || "Operator check failed.");
      const status = data.status;
      if (status.error) throw new Error(status.error);
      element("tailscale-status").textContent = status.installed && status.ready_replicas
        ? "Tailscale operator is ready. Exposure is applied only on deployment."
        : "Tailscale operator is not ready. Install it before deploying exposure.";
    })
    .catch((error) => { element("tailscale-status").textContent = `Operator check failed: ${error.message}`; });
})();
