// Progressive enhancements shared by every dashboard page:
// - <table data-table-tools>: a filter box and sortable column headers.
//   Rows rendered later by page scripts are filtered and sorted automatically.
// - [data-copy]: a copy-to-clipboard button (copies data-copy, or the element's text).
// - "/" focuses the first table filter when the user is not typing elsewhere.
(() => {
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
  const isPlaceholderRow = row => row.cells.length === 1 && row.cells[0].colSpan > 1;
  const cellText = (row, index) => (row.cells[index]?.textContent || "").trim();

  function enhanceTable(table) {
    const body = table.tBodies[0];
    const headers = Array.from(table.tHead?.rows[0]?.cells || []);
    if (!body || table.dataset.tableToolsReady) return;
    table.dataset.tableToolsReady = "1";
    const label = table.closest("[aria-label]")?.getAttribute("aria-label")
      || table.closest("section, .panel")?.querySelector("h2, h3")?.textContent?.trim()
      || "table";
    const state = { query: "", column: -1, direction: 1 };

    const bar = document.createElement("div");
    bar.className = "table-tools";
    const input = document.createElement("input");
    input.type = "search";
    input.className = "table-filter";
    input.placeholder = "Filter rows (press /)";
    input.setAttribute("aria-label", `Filter ${label}`);
    const count = document.createElement("span");
    count.className = "table-count";
    count.setAttribute("aria-live", "polite");
    bar.append(input, count);
    const anchor = table.closest(".table-wrap, [role='region']") || table;
    anchor.before(bar);

    let applying = false;
    const apply = () => {
      if (applying) return;
      applying = true;
      const rows = Array.from(body.rows);
      const dataRows = rows.filter(row => !isPlaceholderRow(row));
      if (state.column >= 0) {
        dataRows
          .sort((a, b) => state.direction * collator.compare(cellText(a, state.column), cellText(b, state.column)))
          .forEach(row => body.appendChild(row));
      }
      const query = state.query.toLowerCase();
      let shown = 0;
      dataRows.forEach(row => {
        const match = !query || row.textContent.toLowerCase().includes(query);
        row.hidden = !match;
        if (match) shown += 1;
      });
      count.textContent = query ? `${shown} of ${dataRows.length} rows` : dataRows.length ? `${dataRows.length} rows` : "";
      observer.takeRecords();
      applying = false;
    };
    const observer = new MutationObserver(apply);
    observer.observe(body, { childList: true });

    input.addEventListener("input", () => {
      state.query = input.value.trim();
      apply();
    });

    headers.forEach((th, index) => {
      const title = th.textContent.trim();
      if (!title || /^actions?$/i.test(title) || th.hasAttribute("data-no-sort")) return;
      const button = document.createElement("button");
      button.type = "button";
      button.className = "sort-button";
      button.textContent = title;
      th.replaceChildren(button);
      th.setAttribute("aria-sort", "none");
      button.addEventListener("click", () => {
        state.direction = state.column === index ? -state.direction : 1;
        state.column = index;
        headers.forEach(other => other.hasAttribute("aria-sort") && other.setAttribute("aria-sort", "none"));
        th.setAttribute("aria-sort", state.direction > 0 ? "ascending" : "descending");
        apply();
      });
    });
    apply();
  }

  function enhanceCopyTargets(root) {
    root.querySelectorAll("[data-copy]:not([data-copy-ready])").forEach(target => {
      target.dataset.copyReady = "1";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "copy-button";
      button.textContent = "Copy";
      button.setAttribute("aria-label", `Copy ${target.getAttribute("data-copy-label") || "value"}`);
      target.after(button);
    });
  }

  document.addEventListener("click", async event => {
    const button = event.target.closest?.(".copy-button");
    if (!button) return;
    const target = button.previousElementSibling;
    const value = target?.getAttribute("data-copy") || target?.textContent?.trim() || "";
    try {
      await navigator.clipboard.writeText(value);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Copy failed";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  });

  document.addEventListener("keydown", event => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
    const active = document.activeElement;
    if (active && (active.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName))) return;
    const filter = document.querySelector(".table-filter");
    if (!filter) return;
    event.preventDefault();
    filter.focus();
  });

  function init() {
    document.querySelectorAll("table[data-table-tools]").forEach(enhanceTable);
    enhanceCopyTargets(document);
    new MutationObserver(() => enhanceCopyTargets(document)).observe(document.body, { childList: true, subtree: true });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
