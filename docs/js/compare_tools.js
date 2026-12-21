// Side-by-Side Build Comparator, Saved Builds, Dynamic Checklist, Live Stores & Sync Center

import { LOCAL_ENGINE_URL, SLOT_ORDER, api, escapeHtml, formatMoney, formatSyncTime, getReleasesUrl, safeUrl, state, toast } from "./api.js";

let lastCompareResult = null;
let syncPollTimer = null;

export async function renderCompareAndChecklist(handlers) {
  const panel = document.getElementById("panel-compare");
  const builds = state.bootstrap?.builds || [];
  if (state.compareIds.length === 0 && builds.length >= 2) {
    state.compareIds = [builds[0].id, builds[1].id];
  }

  const checklistGroups = state.analysis?.checklist || [];
  let totalItems = 0;
  let checkedItems = 0;
  for (const g of checklistGroups) {
    for (const it of g.items) {
      totalItems += 1;
      if (state.checklist[it.id]) checkedItems += 1;
    }
  }
  const pctDone = totalItems ? Math.round((checkedItems / totalItems) * 100) : 0;

  const savedBuildsHtml = builds
    .map(
      (b) => `
      <tr>
        <td>
          <strong>${escapeHtml(b.name)}</strong>
          <div class="muted" style="font-size:11px">${escapeHtml(b.description || b.use_case)}</div>
        </td>
        <td class="mono">${escapeHtml(b.region)}</td>
        <td class="mono">${formatMoney(b.budget_native, b.region === "IN" ? "INR" : b.region === "UK" ? "GBP" : b.region === "EU" ? "EUR" : "USD")}</td>
        <td style="text-align:right;white-space:nowrap">
          <label class="toggle-chip" style="padding:3px 7px;font-size:11px">
            <input type="checkbox" data-cmp-check="${escapeHtml(b.id)}" ${state.compareIds.includes(b.id) ? "checked" : ""} /> Compare
          </label>
          <button class="btn btn-primary btn-xs" data-load-build="${escapeHtml(b.id)}">Load</button>
          <button class="btn btn-danger btn-xs" data-del-build="${escapeHtml(b.id)}">Del</button>
        </td>
      </tr>`
    )
    .join("");

  let compareTableHtml = "";
  if (lastCompareResult && (lastCompareResult.compared || []).length >= 2) {
    const cols = lastCompareResult.compared;
    compareTableHtml = `
      <div class="data-table-wrap" style="margin-top:12px">
        <table class="data-table">
          <thead>
            <tr>
              <th>Metric / Slot</th>
              ${cols.map((c) => `<th>${escapeHtml(c.build.name)}</th>`).join("")}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td class="muted">Total Price</td>
              ${cols.map((c) => `<td class="mono strong" style="color:var(--ok)">${formatMoney(c.analysis.cart.split.total, c.analysis.currency)}</td>`).join("")}
            </tr>
            <tr>
              <td class="muted">Avg FPS (${escapeHtml(lastCompareResult.resolution)})</td>
              ${cols.map((c) => `<td class="mono strong" style="color:var(--accent)">${Math.round(c.analysis.performance.avg_fps.active)} FPS</td>`).join("")}
            </tr>
            <tr>
              <td class="muted">Cost / FPS</td>
              ${cols.map((c) => `<td class="mono">${formatMoney(c.analysis.performance.cost_per_fps, c.analysis.currency)}</td>`).join("")}
            </tr>
            <tr>
              <td class="muted">Wattage (Gaming / Rec PSU)</td>
              ${cols.map((c) => `<td class="mono">${c.analysis.compatibility.power.gaming_load_w}W / ${c.analysis.compatibility.power.recommended_psu_w}W</td>`).join("")}
            </tr>
            <tr>
              <td class="muted">Compatibility Score</td>
              ${cols.map((c) => `<td><span class="pill pill-sm ${c.analysis.compatibility.status === "ok" ? "pill-ok" : "pill-warn"}">${c.analysis.compatibility.score}/100</span></td>`).join("")}
            </tr>
            ${SLOT_ORDER.filter((s) => s.group === "core")
              .map(
                (s) => `
                <tr>
                  <td class="muted">${s.label}</td>
                  ${cols
                    .map((c) => {
                      const it = (c.analysis.resolved_items || []).find((x) => x.slot === s.key);
                      if (!it) return `<td style="font-size:12px"><span class="muted">—</span></td>`;
                      const noLive = Boolean(it.no_live_listing || it.missing_from_catalog || it.selected_store_name === "No live listing");
                      return `<td style="font-size:12px">${escapeHtml(it.part.name)}${noLive ? ' <span class="pill pill-sm pill-warn">No live listing</span>' : ""}</td>`;
                    })
                    .join("")}
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  }

  const checklistHtml = checklistGroups
    .map(
      (g) => `
      <div class="checklist-group">
        <div class="strong" style="font-size:13px;margin-bottom:6px">${escapeHtml(g.title)}</div>
        ${g.items
          .map(
            (it) => `
            <label class="checklist-item ${it.highlight ? "highlight" : ""} ${state.checklist[it.id] ? "checked" : ""}">
              <input type="checkbox" data-chk-id="${escapeHtml(it.id)}" ${state.checklist[it.id] ? "checked" : ""} />
              <span>${escapeHtml(it.text)}</span>
            </label>`
          )
          .join("")}
      </div>`
    )
    .join("");

  panel.innerHTML = `
    <div class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div>
          <div class="card-title">Saved Builds &amp; Side-by-Side Comparator</div>
          <div class="muted" style="font-size:12px">Select 2–3 builds to compare prices, FPS, wattage &amp; parts side-by-side</div>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm" id="importJsonBuildBtn">Import JSON</button>
          <button class="btn btn-primary btn-sm" id="runCompareBtn">Compare Selected (${state.compareIds.length})</button>
        </div>
      </div>

      <div class="data-table-wrap">
        <table class="data-table">
          <thead><tr><th>Build Name</th><th>Region</th><th>Budget</th><th style="text-align:right">Actions</th></tr></thead>
          <tbody>${savedBuildsHtml || '<tr><td colspan="4" class="muted">No saved builds yet.</td></tr>'}</tbody>
        </table>
      </div>
      ${compareTableHtml}
    </div>

    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">Interactive PC Assembly &amp; BIOS Checklist</div>
          <div class="muted" style="font-size:12px">Dynamically customized for your exact CPU socket, RAM, GPU connector &amp; cooler</div>
        </div>
        <div class="row-wrap">
          <span class="pill pill-ok mono">${checkedItems}/${totalItems} (${pctDone}%)</span>
          <button class="btn btn-ghost btn-xs" id="resetChecklistBtn">Reset</button>
        </div>
      </div>
      <div class="progress-track" style="margin-bottom:14px">
        <div class="progress-fill" style="width:${pctDone}%"></div>
      </div>
      <div class="grid-2">${checklistHtml}</div>
    </div>
  `;

  panel.querySelectorAll("[data-cmp-check]").forEach((chk) => {
    chk.addEventListener("change", () => {
      const id = chk.dataset.cmpCheck;
      if (chk.checked) {
        if (!state.compareIds.includes(id)) state.compareIds.push(id);
      } else {
        state.compareIds = state.compareIds.filter((x) => x !== id);
      }
      panel.querySelector("#runCompareBtn").textContent = `Compare Selected (${state.compareIds.length})`;
    });
  });

  panel.querySelector("#runCompareBtn")?.addEventListener("click", async () => {
    if (state.compareIds.length < 2) return toast("Select at least 2 builds to compare", "warn");
    try {
      lastCompareResult = await api("/api/compare", {
        method: "POST",
        body: { build_ids: state.compareIds.slice(0, 3), region: state.region, currency: state.currency, resolution: state.resolution },
      });
      renderCompareAndChecklist(handlers);
    } catch (err) {
      toast(`Compare error: ${err.message}`, "err");
    }
  });

  panel.querySelectorAll("[data-load-build]").forEach((btn) => {
    btn.addEventListener("click", () => handlers.loadSavedBuild(btn.dataset.loadBuild));
  });

  panel.querySelectorAll("[data-del-build]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/builds/${encodeURIComponent(btn.dataset.delBuild)}`, { method: "DELETE" });
        await handlers.refreshBootstrap();
        renderCompareAndChecklist(handlers);
        toast("Build deleted", "info");
      } catch (err) {
        toast(`Delete failed: ${err.message}`, "err");
      }
    });
  });

  panel.querySelector("#importJsonBuildBtn")?.addEventListener("click", () => {
    const raw = prompt("Paste RigForge build JSON:");
    if (!raw) return;
    try {
      const obj = JSON.parse(raw);
      state.buildId = null;
      state.buildName = obj.name || "Imported Build";
      state.parts = obj.parts || {};
      handlers.refreshAnalysis();
      handlers.switchTab("builder");
      toast("Imported JSON build!", "ok");
    } catch {
      toast("Invalid JSON format", "err");
    }
  });

  panel.querySelectorAll("[data-chk-id]").forEach((chk) => {
    chk.addEventListener("change", () => {
      state.checklist[chk.dataset.chkId] = chk.checked;
      if (state.buildId) {
        api(`/api/builds/${encodeURIComponent(state.buildId)}`, {
          method: "PUT",
          body: {
            name: state.buildName,
            region: state.region,
            budget_native: state.budgetNative,
            use_case: state.useCase,
            used_mode: state.usedMode,
            parts: state.parts,
            checklist: state.checklist,
          },
        }).catch(() => {});
      }
      renderCompareAndChecklist(handlers);
    });
  });

  panel.querySelector("#resetChecklistBtn")?.addEventListener("click", () => {
    state.checklist = {};
    renderCompareAndChecklist(handlers);
  });
}

export function renderStoresAndSync(handlers) {
  const panel = document.getElementById("panel-stores");
  const stores = state.bootstrap?.stores || [];
  const sync = state.bootstrap?.sync_status || {};
  const alerts = state.bootstrap?.alerts || [];
  const fx = state.bootstrap?.fx_rates || [];

  const liveStores = stores.filter((s) => s.region === state.region || s.platform === "dataset");
  const otherStores = stores.filter((s) => s.region !== state.region && s.platform !== "dataset");

  const renderCard = (s) => {
    const stCls = s.last_status === "ok" ? "ok" : s.last_status && s.last_status !== "ready" ? "err" : "";
    const statusPill =
      s.last_status === "ok"
        ? `<span class="pill pill-sm pill-ok">Synced (${s.last_count})</span>`
        : s.last_status === "ready"
          ? `<span class="pill pill-sm pill-muted">Ready</span>`
          : `<span class="pill pill-sm pill-warn">${escapeHtml(s.last_status)}</span>`;
    const lastSynced = s.last_synced || s.last_sync_at;
    return `
      <div class="store-card ${stCls}">
        <div class="row-wrap" style="justify-content:space-between">
          <strong>${escapeHtml(s.name)}</strong>
          ${statusPill}
        </div>
        <div class="muted" style="font-size:11.5px">
          ${escapeHtml(s.region)} · ${escapeHtml(s.currency)} · <code>${escapeHtml(s.platform)}</code>
        </div>
        <div class="muted" style="font-size:11px">Last synced: ${escapeHtml(formatSyncTime(lastSynced))}</div>
        ${s.last_error ? `<div style="font-size:11px;color:var(--warn)">${escapeHtml(s.last_error.slice(0, 120))}</div>` : ""}
        <div class="row-wrap" style="margin-top:auto">
          <a class="btn btn-ghost btn-xs" href="${escapeHtml(safeUrl(s.base_url))}" target="_blank" rel="noopener">Site ↗</a>
          ${
            s.platform !== "manual"
              ? `<button class="btn btn-sm btn-primary" data-sync-one="${escapeHtml(s.id)}" ${sync.running ? "disabled" : ""}>Sync Now</button>`
              : `<span class="muted" style="font-size:11px">URL import ready</span>`
          }
          ${s.id.startsWith("store-") ? `<button class="btn btn-danger btn-xs" data-del-store="${escapeHtml(s.id)}">✕</button>` : ""}
        </div>
      </div>`;
  };

  const globalLastSynced = sync.last_synced || state.bootstrap?.last_synced || sync.finished_at;
  const isStaticMode = state.backendMode === "static";
  const isHybridMode = state.backendMode === "hybrid";
  const releasesUrl = getReleasesUrl();

  const modeBannerHtml = isStaticMode
    ? `<div class="issue-item info" style="margin-bottom:12px">
         <div class="row-wrap" style="justify-content:space-between;gap:10px">
           <div>
             <div class="issue-title">🌐 GitHub Pages Snapshot Mode (Auto-Updated Every 6 Hours)</div>
             <div class="issue-detail">Viewing verified live store listings from <strong>${escapeHtml(formatSyncTime(globalLastSynced))}</strong>. Start <code>RigForge.exe</code> or <code>rigforge.pyz</code> locally on <code>${LOCAL_ENGINE_URL}</code> to unlock live on-demand store syncing &amp; URL imports.</div>
           </div>
           <div class="row-wrap" style="gap:6px">
             <a class="btn btn-sm" href="${escapeHtml(releasesUrl)}" target="_blank" rel="noopener">Download App ↗</a>
             <button class="btn btn-primary btn-sm" id="connectLocalFromStoresBtn">Connect Local Engine</button>
           </div>
         </div>
       </div>`
    : isHybridMode
      ? `<div class="issue-item" style="margin-bottom:12px;border-left-color:var(--ok);background:var(--ok-dim)">
           <div class="issue-title">🟢 Connected to Local RigForge Engine (${LOCAL_ENGINE_URL})</div>
           <div class="issue-detail">Live on-demand store scraping, custom connectors, and direct URL imports are unlocked.</div>
         </div>`
      : "";

  panel.innerHTML = `
    <div class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div>
          <div class="card-title">Live Store Connectors &amp; Bulk Part Sync</div>
          <div class="muted" style="font-size:12px">
            Pull real prices &amp; stock from Shopify/WooCommerce PC stores or import 2,000+ structured parts from GitHub <code>docyx/pc-part-dataset</code>.
          </div>
        </div>
        <div class="row-wrap">
          <button class="btn btn-sm" id="syncDatasetBtn" ${sync.running ? "disabled" : ""}>Import Global Dataset (2K+)</button>
          <button class="btn btn-primary btn-sm" id="syncAllRegionBtn" ${sync.running ? "disabled" : ""}>
            ${sync.running ? `Syncing ${sync.completed_stores}/${sync.total_stores}…` : `Sync All ${escapeHtml(state.region)} Stores`}
          </button>
        </div>
      </div>

      ${modeBannerHtml}

      ${
        sync.running || globalLastSynced
          ? `<div class="issue-item ${sync.running ? "info" : ""}" style="margin-bottom:12px">
               <div class="issue-title">${sync.running ? "Live sync running in background…" : `Last Synced: ${escapeHtml(formatSyncTime(globalLastSynced))}`}</div>
               <div class="issue-detail">Stores: ${sync.completed_stores || 0}/${sync.total_stores || 0} · Offers updated: <strong>${sync.imported_offers || 0}</strong> · Matched existing: <strong>${sync.matched_existing || 0}</strong> · New parts: <strong>${sync.new_parts || 0}</strong></div>
             </div>`
          : ""
      }

      <div class="eyebrow" style="margin-bottom:6px">${escapeHtml(state.region)} Regional Stores &amp; Dataset</div>
      <div class="grid-3" style="margin-bottom:14px">${liveStores.map(renderCard).join("")}</div>

      <details>
        <summary class="muted" style="cursor:pointer;font-size:12px;margin-bottom:8px">Show Other Regions (${otherStores.length} stores)</summary>
        <div class="grid-3">${otherStores.map(renderCard).join("")}</div>
      </details>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-header"><div class="card-title">Add Custom Shopify / WooCommerce Store</div></div>
        <div class="grid-2" style="gap:10px">
          <div class="field"><label>Store Name</label><input class="input" id="csName" placeholder="e.g., My Local PC Store" /></div>
          <div class="field">
            <label>Platform</label>
            <select class="select" id="csPlatform">
              <option value="shopify">Shopify (/products.json)</option>
              <option value="woocommerce">WooCommerce Store API</option>
              <option value="html_jsonld">HTML JSON-LD</option>
            </select>
          </div>
          <div class="field"><label>Base URL</label><input class="input" id="csUrl" placeholder="https://example.com" /></div>
          <div class="field">
            <label>Region</label>
            <select class="select" id="csRegion">
              <option value="IN">IN (INR)</option>
              <option value="US">US (USD)</option>
              <option value="UK">UK (GBP)</option>
              <option value="EU">EU (EUR)</option>
            </select>
          </div>
        </div>
        <button class="btn btn-primary btn-sm" id="addCustomStoreBtn" style="margin-top:10px">Add Store Connector</button>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">Live Currency FX Rates (Base USD)</div>
          <button class="btn btn-sm" id="refreshFxBtn">Refresh FX</button>
        </div>
        <div class="grid-4" style="gap:8px;margin-bottom:12px">
          ${fx
            .map(
              (r) => `
              <div class="mini-stat">
                <div class="mini-stat-label">${escapeHtml(r.currency)}</div>
                <div class="mini-stat-val">${Number(r.rate_per_usd).toFixed(2)}</div>
              </div>`
            )
            .join("")}
        </div>

        <div class="eyebrow" style="margin-bottom:6px">Active Price Drop Alerts (${alerts.length})</div>
        <div class="data-table-wrap">
          <table class="data-table">
            <tbody>
              ${
                alerts.length
                  ? alerts
                      .map(
                        (al) => `
                        <tr>
                          <td>
                            <div style="font-weight:600;font-size:12px">${escapeHtml(al.part_name)}</div>
                            <div class="muted" style="font-size:11px">Target ${formatMoney(al.target_price_native, al.currency)} · Now ${formatMoney(al.current_price, al.currency)}</div>
                          </td>
                          <td>${al.triggered ? '<span class="pill pill-sm pill-ok">HIT!</span>' : '<span class="pill pill-sm pill-muted">Watch</span>'}</td>
                          <td style="text-align:right"><button class="btn btn-ghost btn-xs" data-del-alert="${al.id}">✕</button></td>
                        </tr>`
                      )
                      .join("")
                  : `<tr><td class="muted" style="font-size:12px">No price alerts yet. Open any part in Catalog → Set Price Drop Alert.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  const triggerSync = async (payload) => {
    if (state.backendMode === "static") {
      const ok = await handlers.connectLocalEngine(true);
      if (!ok) return;
    }
    try {
      const res = await api("/api/sync/start", { method: "POST", body: payload });
      toast(res.started ? "Live store sync started!" : res.message, "info");
      pollSyncStatus(handlers);
      await handlers.refreshBootstrap();
      renderStoresAndSync(handlers);
    } catch (err) {
      toast(`Sync failed: ${err.message}`, "err");
    }
  };

  panel.querySelector("#connectLocalFromStoresBtn")?.addEventListener("click", () => {
    handlers.connectLocalEngine(true);
  });

  panel.querySelector("#syncAllRegionBtn")?.addEventListener("click", () => triggerSync({ region: state.region }));
  panel.querySelector("#syncDatasetBtn")?.addEventListener("click", () => triggerSync({ store_ids: ["docyx_us"] }));
  panel.querySelectorAll("[data-sync-one]").forEach((btn) => {
    btn.addEventListener("click", () => triggerSync({ store_ids: [btn.dataset.syncOne] }));
  });

  panel.querySelectorAll("[data-del-store]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/stores/${encodeURIComponent(btn.dataset.delStore)}`, { method: "DELETE" });
        await handlers.refreshBootstrap();
        renderStoresAndSync(handlers);
      } catch (err) {
        toast(`Delete store failed: ${err.message}`, "err");
      }
    });
  });

  panel.querySelector("#addCustomStoreBtn")?.addEventListener("click", async () => {
    const name = document.getElementById("csName").value.trim();
    const base_url = document.getElementById("csUrl").value.trim();
    const platform = document.getElementById("csPlatform").value;
    const region = document.getElementById("csRegion").value;
    if (!name || !base_url.startsWith("http")) return toast("Enter a valid store name and URL", "warn");
    try {
      await api("/api/stores", { method: "POST", body: { name, base_url, platform, region } });
      await handlers.refreshBootstrap();
      renderStoresAndSync(handlers);
      toast(`Added store: ${name}`, "ok");
    } catch (err) {
      toast(`Failed: ${err.message}`, "err");
    }
  });

  panel.querySelector("#refreshFxBtn")?.addEventListener("click", async () => {
    const btn = document.getElementById("refreshFxBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/fx/refresh", { method: "POST", body: {} });
      toast(res.status === "ok" ? `FX updated from ${res.source}!` : `FX fallback kept: ${res.error}`, res.status === "ok" ? "ok" : "warn");
      await handlers.refreshBootstrap();
      renderStoresAndSync(handlers);
      await handlers.refreshAnalysis();
    } finally {
      btn.disabled = false;
    }
  });

  panel.querySelectorAll("[data-del-alert]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api(`/api/alerts/${btn.dataset.delAlert}`, { method: "DELETE" });
        await handlers.refreshBootstrap();
        renderStoresAndSync(handlers);
      } catch (err) {
        toast(`Delete alert failed: ${err.message}`, "err");
      }
    });
  });
}

export function pollSyncStatus(handlers) {
  if (syncPollTimer) clearInterval(syncPollTimer);
  const dot = document.getElementById("syncDot");
  const lbl = document.getElementById("quickSyncLabel");

  const tick = async () => {
    try {
      const st = await api("/api/sync/status");
      if (state.bootstrap) state.bootstrap.sync_status = st;
      if (st.running) {
        dot?.classList.add("syncing");
        if (lbl) lbl.textContent = `${st.completed_stores}/${st.total_stores}`;
      } else {
        dot?.classList.remove("syncing");
        if (lbl) lbl.textContent = "Sync";
        clearInterval(syncPollTimer);
        syncPollTimer = null;
        await handlers.refreshBootstrap();
        await handlers.refreshAnalysis();
        if (state.activeTab === "stores") renderStoresAndSync(handlers);
        else if (state.activeTab === "catalog") handlers.switchTab("catalog");
        else if (state.activeTab === "laptops") handlers.switchTab("laptops");
        else if (state.activeTab === "autobuilder") handlers.switchTab("autobuilder");
        if (st.imported_offers > 0) {
          toast(`Sync finished: ${st.imported_offers} offers updated (${st.new_parts} new parts)`, "ok");
        }
      }
    } catch {
      clearInterval(syncPollTimer);
      syncPollTimer = null;
    }
  };
  tick();
  syncPollTimer = setInterval(tick, 1800);
}
