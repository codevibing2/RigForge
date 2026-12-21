// Part Catalog, Deal Hunter, SVG 30-Day Price History Drawer, Alerts & Custom Part Creator

import {
  CATEGORY_LABELS,
  SLOT_ORDER,
  api,
  closeModal,
  colorHex,
  escapeHtml,
  formatMoney,
  formatSyncTime,
  openDrawer,
  openModal,
  partSpecChips,
  safeUrl,
  state,
  toast,
} from "./api.js";
import { openImportUrlModal } from "./builder.js";

const catalogFilter = {
  q: "",
  sort: "value",
  inStock: false,
  dealsOnly: false,
  compatibleOnly: false,
  color: "any",
  brand: "any",
  socket: "any",
  ddrType: "any",
};

let lastCatalogData = null;
let catalogRequestSeq = 0;

function getCatalogTabList(isPicker) {
  const desktopTabs = ["all", "cpu", "gpu", "motherboard", "ram", "storage", "psu", "case", "cooler", "monitor", "keyboard", "mouse", "headset"];
  return isPicker ? desktopTabs : [...desktopTabs, "laptop"];
}

function renderCatalogErrorState(panel, cat, err, handlers) {
  const isPicker = Boolean(state.catalogPickerSlot);
  const catTabs = getCatalogTabList(isPicker)
    .map(
      (c) =>
        `<button class="cat-tab ${cat === c ? "active" : ""}" data-cat="${c}">${escapeHtml(CATEGORY_LABELS[c] || c)}</button>`
    )
    .join("");

  const isWarming = Boolean(err?.isNetworkError);
  const title = isWarming ? "Backend is still warming up or unreachable" : "Failed to load Part Catalog";
  const hint = isWarming
    ? "The local RigForge server may still be initializing or temporarily busy. Click Retry to reload the catalog."
    : "The server returned an error while loading parts. Check the details below and try again.";

  panel.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">Part Catalog &amp; Deal Hunter</div>
          <div class="muted" style="font-size:12px">${escapeHtml(state.region)} (${escapeHtml(state.currency)})</div>
        </div>
        <button class="btn btn-primary btn-sm" id="catRetryTopBtn">Retry Load</button>
      </div>

      <div class="cat-tabs">${catTabs}</div>

      <div class="issue-item error" style="margin:12px 0">
        <div class="issue-title">⚠️ ${escapeHtml(title)}</div>
        <div class="issue-detail" style="margin-top:4px">${escapeHtml(err?.message || "Unknown error")}</div>
        <div class="muted" style="font-size:12px;margin-top:6px">${escapeHtml(hint)}</div>
        <div class="row-wrap" style="margin-top:12px;gap:8px">
          <button class="btn btn-primary btn-sm" id="catRetryBtn">↻ Retry Loading Catalog</button>
          <button class="btn btn-sm" id="catResetAndRetryBtn">Reset Filters &amp; Retry</button>
        </div>
      </div>
    </div>
  `;

  panel.querySelectorAll("[data-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.catalogPickerSlot = null;
      state.catalogCategory = btn.dataset.cat;
      loadAndRenderCatalog(handlers);
    });
  });
  panel.querySelector("#catRetryTopBtn")?.addEventListener("click", () => loadAndRenderCatalog(handlers));
  panel.querySelector("#catRetryBtn")?.addEventListener("click", () => loadAndRenderCatalog(handlers));
  panel.querySelector("#catResetAndRetryBtn")?.addEventListener("click", () => {
    Object.assign(catalogFilter, {
      q: "",
      sort: "value",
      inStock: false,
      dealsOnly: false,
      compatibleOnly: false,
      color: "any",
      brand: "any",
      socket: "any",
      ddrType: "any",
    });
    loadAndRenderCatalog(handlers);
  });
}

export async function loadAndRenderCatalog(handlers) {
  const panel = document.getElementById("panel-catalog");
  if (!panel) return;
  const reqId = ++catalogRequestSeq;
  const cat = state.catalogPickerSlot ? (state.catalogPickerSlot === "extra_storage" ? "storage" : state.catalogPickerSlot) : state.catalogCategory;

  if (!lastCatalogData) {
    panel.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div class="card-title">Part Catalog &amp; Deal Hunter</div>
          <span class="pill pill-info">Loading…</span>
        </div>
        <div class="muted" style="padding:28px;text-align:center">Loading parts for ${escapeHtml(state.region)} (${escapeHtml(state.currency)})…</div>
      </div>
    `;
  }

  const qs = new URLSearchParams({
    category: cat,
    q: catalogFilter.q,
    region: state.region,
    currency: state.currency,
    sort: catalogFilter.sort,
    in_stock: catalogFilter.inStock ? "1" : "0",
    deals_only: catalogFilter.dealsOnly ? "1" : "0",
    color: catalogFilter.color,
    brand: catalogFilter.brand,
    socket: catalogFilter.socket,
    ddr_type: catalogFilter.ddrType,
    used_mode: state.usedMode ? "1" : "0",
    compact: "1",
    limit: "100",
  });
  if (catalogFilter.compatibleOnly && cat !== "all") {
    qs.set("compat_parts", JSON.stringify(state.parts));
  }

  try {
    const data = await api(`/api/parts?${qs.toString()}`, { retries: 2 });
    if (reqId !== catalogRequestSeq) return;
    lastCatalogData = data;
  } catch (err) {
    if (reqId !== catalogRequestSeq) return;
    toast(`Catalog load error: ${err.message}`, "err");
    renderCatalogErrorState(panel, cat, err, handlers);
    return;
  }

  const items = lastCatalogData.items || [];
  const facets = lastCatalogData.facets || {};
  const totalCatalogParts = Number(state.bootstrap?.total_parts ?? lastCatalogData.total ?? 0);
  const syncStatus = state.bootstrap?.sync_status || {};
  const isSyncRunning = Boolean(syncStatus.running);

  if (totalCatalogParts === 0 && items.length === 0) {
    panel.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Part Catalog &amp; Deal Hunter</div>
            <div class="muted" style="font-size:12px">0 live-synced parts · ${escapeHtml(state.region)} (${escapeHtml(state.currency)})</div>
          </div>
          <div class="row-wrap">
            <button class="btn btn-sm" id="catEmptyImportUrlBtn">Import from URL</button>
            <button class="btn btn-sm" id="catEmptyStoresBtn">Manage Stores</button>
          </div>
        </div>

        <div style="text-align:center;padding:42px 24px;max-width:560px;margin:0 auto">
          <div style="font-size:32px;margin-bottom:10px">🛒</div>
          <h3 style="margin:0 0 8px">No Live Store Listings Synced Yet</h3>
          <p class="muted" style="font-size:13px;line-height:1.55;margin:0 0 20px">
            RigForge starts with zero synthetic or placeholder parts. Sync live ${escapeHtml(state.region)} PC hardware stores to populate real prices, stock status, and direct clickable product URLs.
          </p>
          <div class="row-wrap" style="justify-content:center;gap:10px">
            <button class="btn btn-primary" id="catSyncLiveNowBtn" ${isSyncRunning ? "disabled" : ""}>
              ${isSyncRunning ? `Syncing Live Stores (${syncStatus.completed_stores || 0}/${syncStatus.total_stores || 0})…` : "↻ Sync Live Stores Now"}
            </button>
            <button class="btn" id="catEmptyImportUrlBtn2">Paste Store Product URL</button>
          </div>
        </div>
      </div>
    `;
    panel.querySelector("#catSyncLiveNowBtn")?.addEventListener("click", () => {
      handlers.triggerLiveSync({ region: state.region });
    });
    panel.querySelector("#catEmptyImportUrlBtn")?.addEventListener("click", () => openImportUrlModal(handlers));
    panel.querySelector("#catEmptyImportUrlBtn2")?.addEventListener("click", () => openImportUrlModal(handlers));
    panel.querySelector("#catEmptyStoresBtn")?.addEventListener("click", () => handlers.switchTab("stores"));
    return;
  }

  const isPicker = Boolean(state.catalogPickerSlot);
  const isLaptopView = cat === "laptop" && !isPicker;
  const laptopCount = Number(state.bootstrap?.category_counts?.laptop ?? 0);
  const catTabs = getCatalogTabList(isPicker)
    .map((c) => {
      const baseLbl = CATEGORY_LABELS[c] || c;
      const lbl = c === "laptop" && laptopCount > 0 ? `${baseLbl} (${laptopCount})` : baseLbl;
      return `<button class="cat-tab ${cat === c ? "active" : ""}" data-cat="${c}">${escapeHtml(lbl)}</button>`;
    })
    .join("");

  const pickerBanner = state.catalogPickerSlot
    ? `<div class="issue-item info row-wrap" style="justify-content:space-between;margin-bottom:12px">
         <div><strong>Selecting for slot:</strong> ${escapeHtml(state.catalogPickerSlot.toUpperCase())} <span class="muted">(desktop components only — laptops hidden)</span></div>
         <button class="btn btn-xs" id="cancelPickerBtn">Cancel Selection</button>
       </div>`
    : "";

  const rowsHtml = items.length
    ? items
        .map((p) => {
          const isLaptopItem = p.category === "laptop";
          const chips = partSpecChips(p)
            .slice(0, isLaptopItem ? 6 : 4)
            .map((ch) => `<span class="spec-chip">${escapeHtml(ch)}</span>`)
            .join("");
          const buyLink = safeUrl(p.best_url);
          return `
            <tr>
              <td>
                <div class="part-title" data-open-part="${escapeHtml(p.id)}">${escapeHtml(p.name)}</div>
                <div class="spec-chips">
                  <span class="spec-chip"><span class="swatch" style="background:${colorHex(p.color)}"></span>${escapeHtml(p.brand)}</span>
                  ${chips}
                  ${p.deal_badge ? `<span class="pill pill-sm pill-ok">${escapeHtml(p.deal_badge)}</span>` : ""}
                </div>
              </td>
              <td class="mono">${p.perf_score ? Math.round(p.perf_score) : "—"}</td>
              <td class="mono">${
                isLaptopItem
                  ? `<span title="Productivity Score">${p.work_score ? Math.round(p.work_score) : "—"}</span>`
                  : p.cost_per_fps > 0
                    ? formatMoney(p.cost_per_fps)
                    : `<span class="muted">${p.value_score || "—"}</span>`
              }</td>
              <td>
                <div style="font-size:12px">
                  ${escapeHtml(p.best_store_name || "—")}
                  ${buyLink ? `<a class="btn btn-ghost btn-xs" href="${escapeHtml(buyLink)}" target="_blank" rel="noopener" title="Open live store listing" style="padding:1px 4px;margin-left:3px">↗</a>` : ""}
                </div>
                <div class="muted" style="font-size:11px">${p.store_count ? `${p.store_count} store${p.store_count === 1 ? "" : "s"}` : "FX converted"} · ${p.in_stock ? '<span style="color:var(--ok)">In Stock</span>' : '<span style="color:var(--err)">OOS</span>'}</div>
              </td>
              <td class="mono strong" style="text-align:right;white-space:nowrap">
                ${formatMoney(p.best_price)}
                ${p.discount_pct >= 5 ? `<div style="font-size:10.5px;color:var(--ok)">-${Math.round(p.discount_pct)}% ${p.mrp_estimated ? "est. MSRP" : "MRP"}</div>` : ""}
              </td>
              <td style="text-align:right;white-space:nowrap">
                <button class="btn btn-ghost btn-xs" data-open-part="${escapeHtml(p.id)}">Details</button>
                ${
                  isLaptopItem
                    ? buyLink
                      ? `<a class="btn btn-primary btn-xs" href="${escapeHtml(buyLink)}" target="_blank" rel="noopener">Store ↗</a>`
                      : ""
                    : `<button class="btn btn-primary btn-xs" data-add-part="${escapeHtml(p.id)}" data-add-cat="${escapeHtml(p.category)}" data-add-store="${escapeHtml(p.best_store_id || "")}">${state.catalogPickerSlot ? "Select" : "+ Build"}</button>`
                }
              </td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="6" class="muted" style="text-align:center;padding:28px">${
        isLaptopView
          ? "No live-synced laptops match your filters yet. Sync Indian stores to pull live laptop listings."
          : "No parts match your filters. Try clearing filters or syncing more stores."
      }</td></tr>`;

  panel.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">${isLaptopView ? "Laptops · Live Store Listings" : "Part Catalog &amp; Deal Hunter"}</div>
          <div class="muted" style="font-size:12px">Showing <strong>${items.length}</strong> of ${lastCatalogData.total} matching ${isLaptopView ? "laptops" : "parts"} · ${escapeHtml(state.region)} (${escapeHtml(state.currency)})</div>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm" id="catImportUrlBtn">Import from URL</button>
          <button class="btn btn-sm btn-primary" id="catAddCustomBtn">+ Custom Part</button>
        </div>
      </div>

      ${pickerBanner}
      <div class="cat-tabs">${catTabs}</div>

      <div class="row-wrap" style="margin-bottom:12px;gap:8px">
        <input class="input" id="catSearchInput" placeholder="${isLaptopView ? "Search laptop model, CPU, GPU, RAM (e.g., LOQ, RTX 5060, Vivobook, OLED)…" : "Search model, chipset, brand (e.g., 7800X3D, RTX 5070, White)…"}" value="${escapeHtml(catalogFilter.q)}" style="flex:1;min-width:220px" />
        <select class="select" id="catSortSelect">
          <option value="value" ${catalogFilter.sort === "value" ? "selected" : ""}>Sort: Best Value</option>
          <option value="price_asc" ${catalogFilter.sort === "price_asc" ? "selected" : ""}>Sort: Price Low → High</option>
          <option value="price_desc" ${catalogFilter.sort === "price_desc" ? "selected" : ""}>Sort: Price High → Low</option>
          ${isLaptopView ? "" : `<option value="cost_per_fps" ${catalogFilter.sort === "cost_per_fps" ? "selected" : ""}>Sort: Lowest Cost/FPS (GPU)</option>`}
          <option value="discount" ${catalogFilter.sort === "discount" ? "selected" : ""}>Sort: Biggest Discount</option>
          <option value="perf" ${catalogFilter.sort === "perf" ? "selected" : ""}>Sort: Highest Performance</option>
        </select>
        <select class="select" id="catColorSelect">
          <option value="any">Any Color</option>
          <option value="white" ${catalogFilter.color === "white" ? "selected" : ""}>White</option>
          <option value="black" ${catalogFilter.color === "black" ? "selected" : ""}>Black</option>
          <option value="silver" ${catalogFilter.color === "silver" ? "selected" : ""}>Silver</option>
          <option value="wood" ${catalogFilter.color === "wood" ? "selected" : ""}>Wood</option>
          <option value="rgb" ${catalogFilter.color === "rgb" ? "selected" : ""}>RGB</option>
          <option value="sff" ${catalogFilter.color === "sff" ? "selected" : ""}>SFF / ITX</option>
        </select>
        <select class="select" id="catBrandSelect">
          <option value="any">Any Brand</option>
          ${(facets.brands || []).map((b) => `<option value="${escapeHtml(b)}" ${catalogFilter.brand === b ? "selected" : ""}>${escapeHtml(b)}</option>`).join("")}
        </select>
        ${
          !isLaptopView && (facets.sockets || []).length
            ? `<select class="select" id="catSocketSelect">
                 <option value="any">Any Socket</option>
                 ${facets.sockets.map((s) => `<option value="${escapeHtml(s)}" ${catalogFilter.socket === s ? "selected" : ""}>${escapeHtml(s)}</option>`).join("")}
               </select>`
            : ""
        }
        ${
          !isLaptopView && (facets.ddr_types || []).length
            ? `<select class="select" id="catDdrSelect">
                 <option value="any">Any DDR</option>
                 ${facets.ddr_types.map((d) => `<option value="${escapeHtml(d)}" ${catalogFilter.ddrType === d ? "selected" : ""}>${escapeHtml(d)}</option>`).join("")}
               </select>`
            : ""
        }
      </div>

      <div class="row-wrap" style="margin-bottom:12px">
        <label class="toggle-chip"><input type="checkbox" id="catInStock" ${catalogFilter.inStock ? "checked" : ""} /> In-Stock Only</label>
        <label class="toggle-chip"><input type="checkbox" id="catDealsOnly" ${catalogFilter.dealsOnly ? "checked" : ""} /> Hot Deals / Historic Lows</label>
        ${isLaptopView ? "" : `<label class="toggle-chip"><input type="checkbox" id="catCompatOnly" ${catalogFilter.compatibleOnly ? "checked" : ""} /> Compatible with Active Build</label>`}
        <div class="spacer"></div>
        <button class="btn btn-ghost btn-xs" id="catResetFiltersBtn">Reset Filters</button>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>${isLaptopView ? "Laptop &amp; Parsed Specs" : "Component &amp; Specs"}</th>
              <th>${isLaptopView ? "Gaming" : "Perf"}</th>
              <th>${isLaptopView ? "Work" : cat === "gpu" ? "Cost/FPS" : "Value"}</th>
              <th>Best Store</th>
              <th style="text-align:right">Price</th>
              <th style="text-align:right">Action</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </div>
  `;

  // Events
  panel.querySelectorAll("[data-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.catalogPickerSlot = null;
      state.catalogCategory = btn.dataset.cat;
      catalogFilter.socket = "any";
      catalogFilter.ddrType = "any";
      catalogFilter.brand = "any";
      document.querySelectorAll(".nav-tab").forEach((navBtn) => {
        if (btn.dataset.cat === "laptop") {
          navBtn.classList.toggle("active", navBtn.dataset.tab === "laptops");
        } else {
          navBtn.classList.toggle("active", navBtn.dataset.tab === "catalog");
        }
      });
      loadAndRenderCatalog(handlers);
    });
  });
  panel.querySelector("#cancelPickerBtn")?.addEventListener("click", () => {
    state.catalogPickerSlot = null;
    handlers.switchTab("builder");
  });

  let searchTimer = null;
  panel.querySelector("#catSearchInput")?.addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    catalogFilter.q = e.target.value;
    searchTimer = setTimeout(() => loadAndRenderCatalog(handlers), 220);
  });
  panel.querySelector("#catSortSelect")?.addEventListener("change", (e) => {
    catalogFilter.sort = e.target.value;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catColorSelect")?.addEventListener("change", (e) => {
    catalogFilter.color = e.target.value;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catBrandSelect")?.addEventListener("change", (e) => {
    catalogFilter.brand = e.target.value;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catSocketSelect")?.addEventListener("change", (e) => {
    catalogFilter.socket = e.target.value;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catDdrSelect")?.addEventListener("change", (e) => {
    catalogFilter.ddrType = e.target.value;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catInStock")?.addEventListener("change", (e) => {
    catalogFilter.inStock = e.target.checked;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catDealsOnly")?.addEventListener("change", (e) => {
    catalogFilter.dealsOnly = e.target.checked;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catCompatOnly")?.addEventListener("change", (e) => {
    catalogFilter.compatibleOnly = e.target.checked;
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catResetFiltersBtn")?.addEventListener("click", () => {
    Object.assign(catalogFilter, { q: "", sort: "value", inStock: false, dealsOnly: false, compatibleOnly: false, color: "any", brand: "any", socket: "any", ddrType: "any" });
    loadAndRenderCatalog(handlers);
  });
  panel.querySelector("#catImportUrlBtn")?.addEventListener("click", () => openImportUrlModal(handlers));
  panel.querySelector("#catAddCustomBtn")?.addEventListener("click", () => openCustomPartModal(handlers));

  panel.querySelectorAll("[data-open-part]").forEach((el) => {
    el.addEventListener("click", () => inspectPartDrawer(el.dataset.openPart, handlers));
  });

  panel.querySelectorAll("[data-add-part]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pid = btn.dataset.addPart;
      const pcat = btn.dataset.addCat;
      const storeId = btn.dataset.addStore;
      const ok = await handlers.assignPartToBuild(state.catalogPickerSlot || pcat, pid, storeId);
      if (ok && state.catalogPickerSlot) {
        state.catalogPickerSlot = null;
        handlers.switchTab("builder");
      }
    });
  });
}

function renderPriceHistorySvg(history, stats, currency) {
  if (!history || history.length === 0) {
    return `<div class="muted" style="font-size:12px;padding:12px;text-align:center">No live price snapshots recorded yet.</div>`;
  }
  if (history.length === 1) {
    const pt = history[0];
    const p = Number(pt.price_native || stats.latest || stats.min || 0);
    return `
      <div class="blueprint-wrap">
        <svg viewBox="0 0 480 90" width="100%">
          <line x1="20" y1="45" x2="460" y2="45" stroke="#38bdf8" stroke-width="2" stroke-dasharray="5 4" opacity="0.65"/>
          <circle cx="240" cy="45" r="5" fill="#0ea5e9"><title>${escapeHtml((pt.recorded_at || "").slice(0, 10))}: ${formatMoney(p, currency)}</title></circle>
          <text x="240" y="28" fill="#e2e8f0" font-size="11" font-family="monospace" text-anchor="middle">${escapeHtml(formatMoney(p, currency))} (Live Baseline)</text>
          <text x="240" y="72" fill="#94a3b8" font-size="9.5" font-family="monospace" text-anchor="middle">Recorded ${escapeHtml((pt.recorded_at || "").slice(0, 10))} · Sync again later to track drops</text>
        </svg>
        <div class="blueprint-stats">
          <div class="mini-stat"><div class="mini-stat-label">Min</div><div class="mini-stat-val" style="color:var(--ok)">${formatMoney(stats.min || p, currency)}</div></div>
          <div class="mini-stat"><div class="mini-stat-label">Avg</div><div class="mini-stat-val">${formatMoney(stats.avg || p, currency)}</div></div>
          <div class="mini-stat"><div class="mini-stat-label">Max</div><div class="mini-stat-val" style="color:var(--warn)">${formatMoney(stats.max || p, currency)}</div></div>
        </div>
      </div>
    `;
  }
  const w = 480;
  const h = 140;
  const padX = 14;
  const padY = 18;
  const prices = history.map((x) => Number(x.price_native));
  const minP = Math.min(...prices);
  const maxP = Math.max(...prices);
  const span = Math.max(maxP - minP, minP * 0.04, 1);
  const pts = history.map((pt, i) => {
    const x = padX + (i / (history.length - 1)) * (w - padX * 2);
    const y = h - padY - ((Number(pt.price_native) - minP) / span) * (h - padY * 2);
    return { x, y, p: pt.price_native, d: (pt.recorded_at || "").slice(0, 10) };
  });
  const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${h - padY} L${pts[0].x.toFixed(1)},${h - padY} Z`;
  const avgY = h - padY - ((stats.avg - minP) / span) * (h - padY * 2);

  return `
    <div class="blueprint-wrap">
      <svg viewBox="0 0 ${w} ${h}" width="100%">
        <defs>
          <linearGradient id="priceFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.32"/>
            <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.02"/>
          </linearGradient>
        </defs>
        <line x1="${padX}" y1="${avgY.toFixed(1)}" x2="${w - padX}" y2="${avgY.toFixed(1)}" stroke="#f59e0b" stroke-width="1" stroke-dasharray="4 3" opacity="0.7"/>
        <path d="${areaD}" fill="url(#priceFill)"/>
        <path d="${lineD}" fill="none" stroke="#38bdf8" stroke-width="2.2" stroke-linejoin="round"/>
        ${pts.map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3" fill="#0ea5e9"><title>${escapeHtml(p.d)}: ${formatMoney(p.p, currency)}</title></circle>`).join("")}
      </svg>
      <div class="blueprint-stats">
        <div class="mini-stat"><div class="mini-stat-label">30d Min</div><div class="mini-stat-val" style="color:var(--ok)">${formatMoney(stats.min, currency)}</div></div>
        <div class="mini-stat"><div class="mini-stat-label">30d Avg</div><div class="mini-stat-val">${formatMoney(stats.avg, currency)}</div></div>
        <div class="mini-stat"><div class="mini-stat-label">30d Max</div><div class="mini-stat-val" style="color:var(--warn)">${formatMoney(stats.max, currency)}</div></div>
      </div>
    </div>
  `;
}

export async function inspectPartDrawer(partId, handlers) {
  try {
    const data = await api(`/api/parts/${encodeURIComponent(partId)}?region=${encodeURIComponent(state.region)}`);
    const p = data.part;
    const offers = data.offers || [];
    const stats = data.history_stats || {};
    const curr = offers[0]?.currency || state.currency;

    const specsRows = Object.entries(p.specs || {})
      .map(
        ([k, v]) => `
        <tr>
          <td class="muted" style="text-transform:capitalize">${escapeHtml(k.replace(/_/g, " "))}</td>
          <td class="mono">${escapeHtml(Array.isArray(v) ? v.join(", ") : typeof v === "boolean" ? (v ? "Yes" : "No") : String(v))}</td>
        </tr>`
      )
      .join("");

    const offersRows = offers.length
      ? offers
          .map((o) => {
            const url = safeUrl(o.url);
            return `
              <tr>
                <td>
                  <strong>${escapeHtml(o.store_name)}</strong>
                  <div class="muted" style="font-size:11px">${o.in_stock ? '<span style="color:var(--ok)">In Stock</span>' : '<span style="color:var(--err)">Out of Stock</span>'} · ${o.shipping_native > 0 ? `${formatMoney(o.shipping_native, o.currency)} ship` : "Free ship"}${o.last_synced || o.last_checked ? ` · Synced ${escapeHtml(formatSyncTime(o.last_synced || o.last_checked))}` : ""}</div>
                </td>
                <td class="mono strong" style="text-align:right">${formatMoney(o.price_native, o.currency)}</td>
                <td style="text-align:right;white-space:nowrap">
                  ${url ? `<a class="btn btn-ghost btn-xs" href="${escapeHtml(url)}" target="_blank" rel="noopener">Buy ↗</a>` : ""}
                  ${p.category === "laptop" ? "" : `<button class="btn btn-primary btn-xs" data-drawer-use="${escapeHtml(o.store_id)}">Use</button>`}
                </td>
              </tr>`;
          })
          .join("")
      : `<tr><td colspan="3" class="muted">No direct offers in ${escapeHtml(state.region)} yet. Check other regions or sync stores.</td></tr>`;

    const defaultTarget = Math.round((offers[0]?.price_native || 10000) * 0.92);

    openDrawer(
      `${p.category.toUpperCase()} · ${p.brand}`,
      p.name,
      `
        <div class="row-wrap">
          <span class="pill pill-info">Perf ${Math.round(p.perf_score)}</span>
          <span class="pill pill-muted">Work ${Math.round(p.work_score)}</span>
          ${stats.badge ? `<span class="pill pill-ok">${escapeHtml(stats.badge)}</span>` : ""}
          <span class="pill pill-muted"><span class="swatch" style="background:${colorHex(p.color)}"></span>${escapeHtml(p.color)}</span>
        </div>

        <div>
          <div class="eyebrow" style="margin-bottom:6px">Multi-Store Offers (${escapeHtml(state.region)})${data.last_synced ? ` · Last synced ${escapeHtml(formatSyncTime(data.last_synced))}` : ""}</div>
          <table class="data-table"><tbody>${offersRows}</tbody></table>
        </div>

        <div>
          <div class="eyebrow" style="margin-bottom:6px">30-Day Price History</div>
          ${renderPriceHistorySvg(data.history, stats, curr)}
        </div>

        <div class="card" style="padding:12px">
          <div class="eyebrow" style="margin-bottom:6px">Set Price Drop Alert</div>
          <div class="row-wrap">
            <input class="input mono" id="alertTargetInput" type="number" value="${defaultTarget}" style="flex:1" />
            <button class="btn btn-sm btn-primary" id="saveAlertBtn">Alert Me</button>
          </div>
        </div>

        <div>
          <div class="eyebrow" style="margin-bottom:6px">Engineering Specifications</div>
          <table class="data-table"><tbody>${specsRows}</tbody></table>
        </div>
      `
    );

    document.querySelectorAll("[data-drawer-use]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await handlers.assignPartToBuild(p.category, p.id, btn.dataset.drawerUse);
      });
    });

    document.getElementById("saveAlertBtn")?.addEventListener("click", async () => {
      const target = Number(document.getElementById("alertTargetInput").value || 0);
      if (target <= 0) return;
      try {
        await api("/api/alerts", {
          method: "POST",
          body: { part_id: p.id, region: state.region, target_price: target, currency: curr },
        });
        toast(`Price alert set at ${formatMoney(target, curr)}`, "ok");
      } catch (err) {
        toast(`Alert failed: ${err.message}`, "err");
      }
    });
  } catch (err) {
    toast(`Could not load part details: ${err.message}`, "err");
  }
}

function openCustomPartModal(handlers) {
  openModal(
    "Add Custom Hardware Part",
    `
      <div class="grid-2">
        <div class="field">
          <label>Part Name</label>
          <input class="input" id="cpName" placeholder="e.g., Used RTX 3080 10GB FE" />
        </div>
        <div class="field">
          <label>Category</label>
          <select class="select" id="cpCat">
            ${SLOT_ORDER.map((s) => `<option value="${s.key}">${s.label}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>Price (${state.currency})</label>
          <input class="input mono" id="cpPrice" type="number" placeholder="32000" />
        </div>
        <div class="field">
          <label>Store / Seller Name</label>
          <input class="input" id="cpStore" value="Local Shop / OLX" />
        </div>
        <div class="field">
          <label>Brand</label>
          <input class="input" id="cpBrand" placeholder="NVIDIA / AMD / Custom" />
        </div>
        <div class="field">
          <label>Color</label>
          <select class="select" id="cpColor">
            <option value="black">Black</option>
            <option value="white">White</option>
            <option value="silver">Silver</option>
            <option value="grey">Grey</option>
            <option value="wood">Wood</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label>Listing URL (optional)</label>
        <input class="input" id="cpUrl" placeholder="https://..." />
      </div>
      <div class="row-wrap" style="justify-content:flex-end">
        <button class="btn btn-sm" id="cpCancelBtn">Cancel</button>
        <button class="btn btn-primary btn-sm" id="cpSaveBtn">Save &amp; Add to Build</button>
      </div>
    `
  );
  document.getElementById("cpCancelBtn")?.addEventListener("click", closeModal);
  document.getElementById("cpSaveBtn")?.addEventListener("click", async () => {
    const name = document.getElementById("cpName").value.trim();
    const category = document.getElementById("cpCat").value;
    const price = Number(document.getElementById("cpPrice").value || 0);
    if (!name || price <= 0) return toast("Name and positive price required", "warn");
    try {
      const res = await api("/api/parts/custom", {
        method: "POST",
        body: {
          name,
          category,
          price,
          region: state.region,
          currency: state.currency,
          store_name: document.getElementById("cpStore").value.trim(),
          brand: document.getElementById("cpBrand").value.trim(),
          color: document.getElementById("cpColor").value,
          url: document.getElementById("cpUrl").value.trim(),
        },
      });
      await handlers.assignPartToBuild(category, res.part_id, "");
      closeModal();
      toast(`Added custom part: ${name}`, "ok");
      loadAndRenderCatalog(handlers);
    } catch (err) {
      toast(`Failed: ${err.message}`, "err");
    }
  });
}
