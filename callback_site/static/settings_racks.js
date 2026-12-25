const rackRowsEl = document.getElementById("rack-rows");
const racksStatusEl = document.getElementById("racks-status");
const addRackBtn = document.getElementById("add-rack");
const saveRacksBtn = document.getElementById("save-racks");

function addRackRow(rack = {}, isDefault = false) {
  const tr = document.createElement("tr");
  tr.dataset.previousName = rack.name || "";
  tr.innerHTML = `
    <td><input class="rack-name" maxlength="64" placeholder="Rack A" aria-label="Rack name"></td>
    <td><input class="rack-prefix" maxlength="40" placeholder="rack-a-" aria-label="Hostname prefix"></td>
    <td><input class="rack-default" type="radio" name="default-rack" aria-label="Default rack"></td>
    <td><button type="button" class="secondary rack-remove">Remove</button></td>
  `;
  tr.querySelector(".rack-name").value = rack.name || "";
  tr.querySelector(".rack-prefix").value = rack.hostname_prefix || "";
  tr.querySelector(".rack-default").checked = isDefault;
  tr.querySelector(".rack-remove").addEventListener("click", () => tr.remove());
  rackRowsEl.appendChild(tr);
  return tr;
}

function renderRacks(data) {
  rackRowsEl.innerHTML = "";
  for (const rack of data.racks || []) {
    addRackRow(rack, rack.name === data.default);
  }
  const count = (data.racks || []).length;
  racksStatusEl.textContent = count
    ? `${count} rack${count === 1 ? "" : "s"}; default: ${data.default || "none (new nodes start unracked)"}.`
    : "No racks yet. Add one so new nodes can be placed in it.";
}

async function loadRacks() {
  try {
    const res = await fetch("/api/racks");
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Failed to load racks.");
    renderRacks(data);
  } catch (err) {
    racksStatusEl.textContent = String(err.message || err);
  }
}

async function saveRacks() {
  const racks = [];
  let defaultRack = "";
  for (const tr of rackRowsEl.querySelectorAll("tr")) {
    const name = tr.querySelector(".rack-name").value.trim();
    if (!name) continue;
    racks.push({
      name,
      hostname_prefix: tr.querySelector(".rack-prefix").value.trim(),
      previous_name: tr.dataset.previousName || "",
    });
    if (tr.querySelector(".rack-default").checked) defaultRack = name;
  }
  saveRacksBtn.disabled = true;
  racksStatusEl.textContent = "Saving racks...";
  try {
    const res = await fetch("/api/racks", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ racks, default: defaultRack }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || "Failed to save racks.");
    renderRacks(data);
    racksStatusEl.textContent = `Saved. ${racksStatusEl.textContent}`;
  } catch (err) {
    racksStatusEl.textContent = `Could not save racks: ${String(err.message || err)}`;
  } finally {
    saveRacksBtn.disabled = false;
  }
}

addRackBtn.addEventListener("click", () => addRackRow({}, !rackRowsEl.querySelector(".rack-default:checked")).querySelector(".rack-name").focus());
saveRacksBtn.addEventListener("click", saveRacks);
loadRacks();
