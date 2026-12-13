function profileArch(profile) {
  return profile === "uefi-x86_64" ? "amd64" : "arm64";
}

function profileCatalog(profile) {
  const installer = ["uefi-x86_64", "uefi-arm64"].includes(profile);
  return imageCatalog.filter((item) => (item.cloud_init_supported !== false || item.workflow === "uefi-installer")
    && Array.isArray(item.profiles) && item.profiles.includes(profile)
    && (!installer || (item.workflow === "uefi-installer" && item.arch === profileArch(profile)
      && item.image_url && /^[a-f0-9]{64}$/i.test(item.image_sha256 || ""))));
}

function isUefiInstaller() {
  return ["uefi-x86_64", "uefi-arm64"].includes(form.profile.value);
}

function updateInstallerWorkflow() {
  const installer = isUefiInstaller();
  const note = document.getElementById("installer-workflow-status");
  note.hidden = !installer;
  note.textContent = installer
    ? "Requires the configured flash-helper service. Only architecture-compatible, checksum-pinned PC installer ISOs are listed; Raspberry Pi disk images cannot be used on a NUC. Choose a pinned ISO and a removable USB stick, then create the installer. Boot that stick on the target to install the OS. Installation is unattended and erases the target's sole eligible internal disk; the USB itself is erased when created. Optional Tailscale joins before the first-boot callback. This does not install K3s. For Ubuntu x86_64, use the callback entry in Node Ops to apply the generic Linux x86_64 baseline and Kubernetes worker settings."
    : "";
  form.querySelector("button[type='submit']").disabled = flashSubmissionPending || !deviceDiscoveryReady || !form.device.value;
  form.querySelector("button[type='submit']").textContent = installer
    ? "Create Unattended Installer USB" : "Format + Write SD Card";
  sdOptionsProfilePiOnlyEl.disabled = installer;
  for (const name of ["image_url", "image_sha256", "image_file", "workspace"]) {
    form[name].disabled = installer;
  }
  if (installer) {
    form.image_file.value = "";
    form.workspace.value = "";
  }
}

function rebuildCatalogFilters() {
  const profile = form.profile.value;
  const entries = profileCatalog(profile);
  const familySelect = form.distro_family;
  const releaseSelect = form.distro_release;

  const prevFamily = familySelect.value;
  const families = [...new Set(entries.map((e) => e.distro))].sort();
  familySelect.innerHTML = "";
  const allFamily = document.createElement("option");
  allFamily.value = "";
  allFamily.textContent = "All distro families";
  familySelect.appendChild(allFamily);
  for (const family of families) {
    const opt = document.createElement("option");
    opt.value = family;
    opt.textContent = family;
    familySelect.appendChild(opt);
  }
  if (prevFamily && families.includes(prevFamily)) {
    familySelect.value = prevFamily;
  }

  const selectedFamily = familySelect.value;
  const familyEntries = selectedFamily ? entries.filter((e) => e.distro === selectedFamily) : entries;
  const prevRelease = releaseSelect.value;
  const releases = [...new Set(familyEntries.map((e) => e.release))].sort();
  releaseSelect.innerHTML = "";
  const allRelease = document.createElement("option");
  allRelease.value = "";
  allRelease.textContent = "All releases";
  releaseSelect.appendChild(allRelease);
  for (const release of releases) {
    const opt = document.createElement("option");
    opt.value = release;
    opt.textContent = release;
    releaseSelect.appendChild(opt);
  }
  if (prevRelease && releases.includes(prevRelease)) {
    releaseSelect.value = prevRelease;
  }

  rebuildPresetOptions();
}

function rebuildPresetOptions() {
  const profile = form.profile.value;
  const family = form.distro_family.value;
  const release = form.distro_release.value;
  const query = (form.image_search.value || "").trim().toLowerCase();
  const select = form.os_preset;
  const previous = select.value;

  let entries = profileCatalog(profile);
  if (family) entries = entries.filter((e) => e.distro === family);
  if (release) entries = entries.filter((e) => e.release === release);
  if (query) {
    entries = entries.filter((e) => {
      const hay = [e.label, e.distro, e.release, e.arch, e.notes].join(" ").toLowerCase();
      return hay.includes(query);
    });
  }

  select.innerHTML = "";
  if (!entries.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = isUefiInstaller()
      ? "No compatible installer matches these filters."
      : "No presets match filters. Use manual URL/file.";
    select.appendChild(opt);
    applyOsPreset();
    return;
  }

  entries.sort((a, b) => {
    if (!!a.local_available !== !!b.local_available) return a.local_available ? -1 : 1;
    if (a.recommended !== b.recommended) return a.recommended ? -1 : 1;
    return a.label.localeCompare(b.label);
  });

  for (const preset of entries) {
    const option = document.createElement("option");
    option.value = preset.id;
    option.textContent = `${preset.local_available ? "✅ Cached" : "⬇️ Pull needed"} • ${preset.label}${preset.recommended ? " [Recommended]" : ""}`;
    option.dataset.imageUrl = preset.image_url || "";
    option.dataset.cachePath = preset.cache_path || "";
    option.dataset.localAvailable = preset.local_available ? "1" : "";
    option.dataset.imageSha256 = preset.image_sha256 || "";
    option.dataset.notes = preset.notes || "";
    option.dataset.docsUrl = preset.docs_url || "";
    option.dataset.arch = preset.arch || "";
    option.dataset.release = preset.release || "";
    option.dataset.distro = preset.distro || "";
    select.appendChild(option);
  }

  if (previous && Array.from(select.options).some((o) => o.value === previous)) {
    select.value = previous;
  }
  applyOsPreset();
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function updatePresetSelectState(localAvailable) {
  form.os_preset.classList.toggle("cached-selected", !!localAvailable);
  form.os_preset.classList.toggle("download-needed", !localAvailable);
}

function applyOsPreset() {
  const selected = form.os_preset.selectedOptions[0];
  const profile = form.profile.value;
  const arch = selected?.dataset?.arch || profileArch(profile);
  if (!selected || !selected.value) {
    form.os_preset.classList.remove("cached-selected", "download-needed");
    osPresetNoteEl.textContent = isUefiInstaller()
      ? `No compatible installer selected for ${profile} (${arch}). Clear the filters and select a pinned installer ISO.`
      : `No preset selected for ${profile} (${arch}). You can provide Image URL or local file manually.`;
    catalogMetaEl.textContent = "Tip: choose a distro family/release or search to narrow options.";
    updateOsScopedOptionsVisibility();
    return;
  }

  const imageUrl = selected.dataset.imageUrl || "";
  const cachePath = selected.dataset.cachePath || "";
  const localAvailable = selected.dataset.localAvailable === "1";
  const imageSha = selected.dataset.imageSha256 || "";
  const notes = selected.dataset.notes || "";
  const docsUrl = selected.dataset.docsUrl || "";
  const distro = selected.dataset.distro || "";
  const release = selected.dataset.release || "";
  form.image_file.value = "";
  form.image_url.value = "";
  form.image_sha256.value = imageSha;
  updatePresetSelectState(localAvailable);
  if (localAvailable && cachePath && !isUefiInstaller()) {
    form.image_file.value = cachePath;
    form.image_url.value = "";
    osPresetNoteEl.textContent = `${distro} ${release} selected for ${profile} (${arch}). Verified cached image found locally 🎉`; 
  } else if (imageUrl) {
    form.image_url.value = imageUrl;
    form.image_file.value = "";
    osPresetNoteEl.textContent = `${distro} ${release} selected for ${profile} (${arch}). Image URL was populated 🌐`;
  } else {
    osPresetNoteEl.textContent = `${distro} ${release} selected. Provide a direct Image URL or local Image File 🙂`;
  }

  const statusPill = localAvailable
    ? `<span class="catalog-pill available">✅ Cached locally</span>`
    : `<span class="catalog-pill missing">⬇️ Needs download</span>`;
  const notesHtml = notes ? `<div>${escapeHtml(notes)}</div>` : "";
  if (docsUrl && /^https?:\/\//i.test(docsUrl)) {
    catalogMetaEl.innerHTML = `<div class="catalog-pills">${statusPill}</div>${notesHtml}<a href="${escapeHtml(docsUrl)}" target="_blank" rel="noopener noreferrer">Open distro download docs 📚</a>`;
  } else {
    const fallback = notes || "No docs URL for this preset. Provide image details manually.";
    catalogMetaEl.innerHTML = `<div class="catalog-pills">${statusPill}</div><div>${escapeHtml(fallback)}</div>`;
  }
  updateOsScopedOptionsVisibility();
  updateInstallerWorkflow();
}

function currentDistroFamilyForOptionScopes() {
  const selected = form.os_preset?.selectedOptions?.[0];
  const fromPreset = String(selected?.dataset?.distro || "").trim().toLowerCase();
  const family = fromPreset || String(form.distro_family?.value || "").trim().toLowerCase();
  return family === "raspberry pi os" ? "debian" : family;
}

function optionScopeMatches(el) {
  if (!cloudInitProfileScopeMatches(el)) return false;
  const distroFamily = currentDistroFamilyForOptionScopes();
  if (isUefiInstaller() && ["install_cli_tools", "packages"].includes(el.dataset.optionKey) && !distroFamily.includes("ubuntu")) return false;
  const requiredDesktop = el.dataset.optionDesktop;
  if (requiredDesktop && document.getElementById("opt_desktop_environment")?.value !== requiredDesktop) return false;
  const allowedOsRaw = String(el.dataset.optionOs || "").trim().toLowerCase();
  if (allowedOsRaw) {
    const allowed = allowedOsRaw.split(",").map((v) => v.trim()).filter(Boolean);
    if (!allowed.some((v) => distroFamily.includes(v))) {
      return false;
    }
  }
  const requiredDistribution = String(el.dataset.optionDistribution || "").trim().toLowerCase();
  if (requiredDistribution) {
    const currentDistribution = String(form.distribution?.value || "").trim().toLowerCase();
    if (currentDistribution !== requiredDistribution) {
      return false;
    }
  }
  const allowedProfilesRaw = String(el.dataset.optionProfile || "").trim().toLowerCase();
  if (allowedProfilesRaw) {
    const allowedProfiles = allowedProfilesRaw.split(/\s+/).filter(Boolean);
    if (!allowedProfiles.includes(String(form.profile?.value || "").trim().toLowerCase())) {
      return false;
    }
  }
  const requiredRoles = String(el.dataset.optionRole || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (requiredRoles.length) {
    const currentRole = String(document.getElementById("opt_k3s_role")?.value || "").trim().toLowerCase();
    if (!requiredRoles.includes(currentRole)) {
      return false;
    }
  }
  return true;
}
