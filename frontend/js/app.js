// RigForge SPA Bootstrap, Global Header Telemetry & Tab Coordinator

import {
  LOCAL_ENGINE_URL,
  REGION_CURRENCY,
  api,
  closeDrawer,
  closeModal,
  detectBackendMode,
  escapeHtml,
  formatMoney,
  formatShortBudget,
  formatSyncTime,
  getReleasesUrl,
  openModal,
  probeLocalEngine,
  state,
  toast,
} from "./api.js";
import { renderAnalytics } from "./analytics.js";
import { renderAutoBuilder } from "./autobuilder.js";
import { renderBuilder } from "./builder.js";
import { inspectPartDrawer, loadAndRenderCatalog } from "./catalog.js";
import { pollSyncStatus, renderCompareAndChecklist, renderStoresAndSync } from "./compare_tools.js";

const handlers = {
  switchTab,
  refreshAnalysis,
  refreshBootstrap,
  updateHud,
  openSlotPicker,
  removeSlot,
  toggleLock,
  changeSlotStore,
  assignPartToBuild,
  saveCurrentBuild,
  loadSavedBuild,
  loadDynamicPreset,
  triggerLiveSync,
  connectLocalEngine,
  inspectPart: (pid) => inspectPartDrawer(pid, handlers),
};

function updateHud() {
  const total = state.analysis?.cart?.split?.total ?? state.analysis?.subtotal ?? 0;
  const budget = state.budgetNative || 1;
  const pct = Math.min(100, Math.round((total / budget) * 100));
  const delta = budget - total;

  document.getElementById("hudTotalSpend").textContent = formatMoney(total);
  document.getElementById("hudBudgetBtn").textContent = formatShortBudget(budget);
  const bar = document.getElementById("hudBudgetBar");
  bar.style.width = `${pct}%`;
  bar.classList.toggle("over", total > budget);

  const deltaEl = document.getElementById("hudBudgetDelta");
  if (total === 0) {
    deltaEl.textContent = "Empty";
    deltaEl.className = "pill pill-sm pill-muted";
  } else if (delta >= 0) {
    deltaEl.textContent = `${formatShortBudget(delta)} left`;
    deltaEl.className = "pill pill-sm pill-ok";
  } else {
    deltaEl.textContent = `+${formatShortBudget(Math.abs(delta))} over`;
    deltaEl.className = "pill pill-sm pill-err";
  }

  const compat = state.analysis?.compatibility;
  const cp = document.getElementById("hudCompatPill");
  if (compat) {
    if (compat.error_count > 0) {
      cp.textContent = `${compat.error_count} Err`;
      cp.className = "pill pill-err";
    } else if (compat.warning_count > 0) {
      cp.textContent = `${compat.warning_count} Warn`;
      cp.className = "pill pill-warn";
    } else {
      cp.textContent = "Compatible";
      cp.className = "pill pill-ok";
    }
  }

  const watt = compat?.power?.gaming_load_w || 0;
  document.getElementById("hudWattPill").textContent = `${watt}W`;
  const fps1440 = Math.round(state.analysis?.performance?.avg_fps?.["1440p"] || 0);
  document.getElementById("hudFpsPill").textContent = `${fps1440} FPS`;

  const nameInput = document.getElementById("activeBuildName");
  if (document.activeElement !== nameInput) {
    nameInput.value = state.buildName;
  }

  const totalParts = state.bootstrap?.total_parts || 0;
  const storesCount = state.bootstrap?.stores?.filter((s) => s.region === state.region).length || 0;
  const modeTag =
    state.backendMode === "hybrid"
      ? " · Local Engine"
      : state.backendMode === "static"
        ? " · 6h Snapshot"
        : "";
  document.getElementById("catalogMetaCount").textContent = `${totalParts} parts · ${storesCount} ${state.region} stores${modeTag}`;

  const syncDot = document.getElementById("syncDot");
  const syncLbl = document.getElementById("quickSyncLabel");
  const syncBtn = document.getElementById("quickSyncBtn");
  const isRunning = Boolean(state.bootstrap?.sync_status?.running);
  if (syncDot && syncLbl && syncBtn && !isRunning) {
    syncDot.classList.toggle("static-mode", state.backendMode === "static");
    if (state.backendMode === "static") {
      syncLbl.textContent = "Snapshot";
      syncBtn.title = `Static 6-hour snapshot (synced ${formatSyncTime(state.bootstrap?.last_synced)}). Click to connect local RigForge.exe (${LOCAL_ENGINE_URL}) for live on-demand sync.`;
    } else if (state.backendMode === "hybrid") {
      syncLbl.textContent = "Live Sync";
      syncBtn.title = `Connected to local RigForge engine (${LOCAL_ENGINE_URL}). Click to sync live store prices.`;
    } else {
      syncLbl.textContent = "Sync";
      syncBtn.title = "Sync live prices & stock from regional stores";
    }
  }
}

function renderActiveTab() {
  if (state.activeTab === "builder") renderBuilder(handlers);
  else if (state.activeTab === "autobuilder") renderAutoBuilder(handlers);
  else if (state.activeTab === "catalog" || state.activeTab === "laptops") loadAndRenderCatalog(handlers);
  else if (state.activeTab === "analytics") renderAnalytics(handlers);
  else if (state.activeTab === "compare") renderCompareAndChecklist(handlers);
  else if (state.activeTab === "stores") renderStoresAndSync(handlers);
}

function switchTab(tab) {
  if (tab === "laptops") {
    state.catalogPickerSlot = null;
    state.catalogCategory = "laptop";
  } else if (tab === "catalog" && !state.catalogPickerSlot && state.catalogCategory === "laptop") {
    state.catalogCategory = "gpu";
  }
  state.activeTab = tab;
  const visualPanel = tab === "laptops" ? "catalog" : tab;
  document.querySelectorAll(".nav-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `panel-${visualPanel}`);
  });
  renderActiveTab();
}

async function refreshBootstrap() {
  const qs = new URLSearchParams({ region: state.region, currency: state.currency });
  const data = await api(`/api/bootstrap?${qs.toString()}`);
  state.bootstrap = data;
  state.presets = data.presets || null;
  const switcher = document.getElementById("quickBuildSwitcher");
  switcher.innerHTML =
    `<option value="">Switch Build…</option>` +
    (data.builds || [])
      .map((b) => `<option value="${escapeHtml(b.id)}" ${b.id === state.buildId ? "selected" : ""}>${escapeHtml(b.name)}</option>`)
      .join("");
  updateHud();
}

async function refreshAnalysis() {
  try {
    state.analysis = await api("/api/analyze", {
      method: "POST",
      body: {
        parts: state.parts,
        region: state.region,
        currency: state.currency,
        resolution: state.resolution,
        upscaling: state.upscaling,
        frame_gen: state.frameGen,
        used_mode: state.usedMode,
        tax_pct: state.taxPct,
        combo_pct: state.comboPct,
      },
    });
    updateHud();
    if (state.activeTab !== "catalog") {
      renderActiveTab();
    }
    return true;
  } catch (err) {
    toast(`Analysis failed: ${err.message}`, "err");
    return false;
  }
}

function openSlotPicker(slot, extraIdx = null) {
  state.catalogPickerSlot = slot;
  state.catalogPickerExtraIdx = extraIdx;
  state.catalogCategory = slot === "extra_storage" ? "storage" : slot;
  switchTab("catalog");
}

async function assignPartToBuild(slot, partId, storeId = "") {
  if (slot === "laptop") {
    toast("Laptops are complete systems and cannot be added to desktop PC component slots.", "warn");
    return false;
  }
  const prevExtraIdx = state.catalogPickerExtraIdx;
  const hadSlot = Object.prototype.hasOwnProperty.call(state.parts, slot);
  const prevSlotValue = hadSlot ? structuredClone(state.parts[slot]) : undefined;

  if (slot === "extra_storage") {
    const arr = Array.isArray(state.parts.extra_storage) ? structuredClone(state.parts.extra_storage) : [];
    const idx = state.catalogPickerExtraIdx;
    const entry = { part_id: partId, store_id: storeId || "" };
    if (idx !== null && idx !== undefined && idx < arr.length) arr[idx] = entry;
    else arr.push(entry);
    state.parts.extra_storage = arr;
    state.catalogPickerExtraIdx = null;
  } else {
    const wasLocked = Boolean(state.parts[slot]?.locked);
    state.parts[slot] = { part_id: partId, store_id: storeId || "", locked: wasLocked };
  }

  const ok = await refreshAnalysis();
  if (!ok) {
    if (hadSlot) state.parts[slot] = prevSlotValue;
    else delete state.parts[slot];
    if (slot === "extra_storage") state.catalogPickerExtraIdx = prevExtraIdx;
    return false;
  }

  if (state.activeTab === "catalog" && !state.catalogPickerSlot) {
    toast("Added part to active build!", "ok");
  }
  return true;
}

function removeSlot(slot, extraIdx = null) {
  if (slot === "extra_storage" && extraIdx !== null) {
    state.parts.extra_storage = (state.parts.extra_storage || []).filter((_, i) => i !== extraIdx);
  } else {
    delete state.parts[slot];
  }
  refreshAnalysis();
}

function toggleLock(slot) {
  if (!state.parts[slot]) return;
  state.parts[slot].locked = !state.parts[slot].locked;
  renderBuilder(handlers);
}

function changeSlotStore(slot, storeId, extraIdx = null) {
  if (slot === "extra_storage" && extraIdx !== null && state.parts.extra_storage?.[extraIdx]) {
    state.parts.extra_storage[extraIdx].store_id = storeId;
  } else if (state.parts[slot]) {
    state.parts[slot].store_id = storeId;
  }
  refreshAnalysis();
}

async function saveCurrentBuild() {
  try {
    const payload = {
      id: state.buildId || undefined,
      name: state.buildName || "Custom Build",
      region: state.region,
      budget_native: state.budgetNative,
      use_case: state.useCase,
      used_mode: state.usedMode,
      parts: state.parts,
      checklist: state.checklist,
    };
    const saved = await api("/api/builds", { method: "POST", body: payload });
    state.buildId = saved.id;
    await refreshBootstrap();
    toast(`Saved "${saved.name}"`, "ok");
  } catch (err) {
    toast(`Save failed: ${err.message}`, "err");
  }
}

async function loadSavedBuild(buildId) {
  if (!buildId) return;
  try {
    const b = await api(`/api/builds/${encodeURIComponent(buildId)}`);
    const snapshot = {
      buildId: state.buildId,
      buildName: state.buildName,
      budgetNative: state.budgetNative,
      useCase: state.useCase,
      usedMode: state.usedMode,
      parts: structuredClone(state.parts),
      checklist: structuredClone(state.checklist),
    };
    state.buildId = b.id;
    state.buildName = b.name;
    state.budgetNative = b.budget_native;
    state.useCase = b.use_case;
    state.usedMode = Boolean(b.used_mode);
    state.parts = b.parts || {};
    state.checklist = b.checklist || {};
    document.getElementById("usedModeToggle").checked = state.usedMode;
    const ok = await refreshAnalysis();
    if (!ok) {
      Object.assign(state, snapshot);
      document.getElementById("usedModeToggle").checked = state.usedMode;
      return;
    }
    switchTab("builder");
    toast(`Loaded "${b.name}"`, "ok");
  } catch (err) {
    toast(`Could not load build: ${err.message}`, "err");
  }
}

async function loadDynamicPreset(preset) {
  if (!preset || !preset.parts) return false;
  const snapshot = {
    buildId: state.buildId,
    buildName: state.buildName,
    budgetNative: state.budgetNative,
    useCase: state.useCase,
    parts: structuredClone(state.parts),
    checklist: structuredClone(state.checklist),
  };
  state.buildId = null;
  state.buildName = preset.name || "Live Preset Build";
  state.budgetNative = Number(preset.budget_native || state.budgetNative);
  state.useCase = preset.use_case || state.useCase;
  state.parts = structuredClone(preset.parts);
  state.checklist = {};
  const ok = await refreshAnalysis();
  if (!ok) {
    Object.assign(state, snapshot);
    return false;
  }
  switchTab("builder");
  toast(`Loaded live preset "${state.buildName}"`, "ok");
  return true;
}

async function connectLocalEngine(showModalIfMissing = true) {
  const ok = await probeLocalEngine(1400);
  if (ok) {
    state.backendMode = "hybrid";
    state.localBackendUrl = LOCAL_ENGINE_URL;
    await refreshBootstrap();
    await refreshAnalysis();
    renderActiveTab();
    toast(`Connected to local RigForge engine (${LOCAL_ENGINE_URL}) — Live Sync unlocked!`, "ok");
    return true;
  }
  if (showModalIfMissing) {
    const relUrl = getReleasesUrl();
    const syncedTxt = formatSyncTime(state.bootstrap?.last_synced);
    openModal(
      "Static Snapshot Mode · Connect Local Engine",
      `
        <p style="font-size:13px;line-height:1.55;margin-bottom:10px">
          You are using the live <strong>GitHub Pages</strong> edition of RigForge. Store prices are auto-updated every <strong>6 hours</strong> from authentic Indian retailers (last snapshot: <strong class="mono">${escapeHtml(syncedTxt)}</strong>).
        </p>
        <p class="muted" style="font-size:12.5px;line-height:1.55;margin-bottom:14px">
          Builds, compatibility checks, bottleneck analysis, and the Auto-Builder all run right here in your browser (saved to <code>localStorage</code>). To unlock <strong>on-demand live store scraping</strong> and <strong>Paste Store URL</strong> imports, launch <code>RigForge.exe</code> or <code>rigforge.pyz</code> locally — this page will automatically connect to <code>${LOCAL_ENGINE_URL}</code>.
        </p>
        <div class="row-wrap" style="justify-content:flex-end;gap:8px">
          <a class="btn btn-sm" href="${escapeHtml(relUrl)}" target="_blank" rel="noopener">Download RigForge.exe / .pyz ↗</a>
          <button class="btn btn-primary btn-sm" id="retryLocalEngineBtn">↻ Retry Local Connection</button>
        </div>
      `
    );
    document.getElementById("retryLocalEngineBtn")?.addEventListener("click", async () => {
      const btn = document.getElementById("retryLocalEngineBtn");
      btn.disabled = true;
      btn.textContent = "Checking…";
      const found = await connectLocalEngine(false);
      if (found) {
        closeModal();
      } else {
        btn.disabled = false;
        btn.textContent = "↻ Retry Local Connection";
        toast(`No local RigForge server detected at ${LOCAL_ENGINE_URL}`, "warn");
      }
    });
  }
  return false;
}

async function triggerLiveSync(options = {}) {
  if (state.backendMode === "static") {
    const connected = await connectLocalEngine(true);
    if (!connected) return null;
  }
  try {
    const payload = { region: state.region, ...options };
    const res = await api("/api/sync/start", {
      method: "POST",
      body: payload,
    });
    toast(res.started ? `Syncing live ${payload.region || state.region} stores…` : res.message, "info");
    if (res.status && state.bootstrap) {
      state.bootstrap.sync_status = res.status;
    }
    pollSyncStatus(handlers);
    renderActiveTab();
    return res;
  } catch (err) {
    toast(`Sync failed: ${err.message}`, "err");
    return null;
  }
}

async function init() {
  // Bind global controls
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.catalogPickerSlot = null;
      switchTab(btn.dataset.tab);
    });
  });

  document.getElementById("brandHome").addEventListener("click", () => switchTab("builder"));
  document.getElementById("closeDrawerBtn").addEventListener("click", closeDrawer);
  document.getElementById("drawerBackdrop").addEventListener("click", closeDrawer);
  document.getElementById("closeModalBtn").addEventListener("click", closeModal);
  document.getElementById("modalBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "modalBackdrop") closeModal();
  });

  document.getElementById("activeBuildName").addEventListener("change", (e) => {
    state.buildName = e.target.value.trim() || "Custom Build";
  });

  document.getElementById("quickBuildSwitcher").addEventListener("change", (e) => {
    if (e.target.value) loadSavedBuild(e.target.value);
  });

  document.getElementById("regionSelect").addEventListener("change", async (e) => {
    const oldCurr = state.currency;
    state.region = e.target.value;
    state.currency = REGION_CURRENCY[state.region] || "USD";
    // Adjust budget target sensibly when switching currencies
    const rates = {};
    for (const r of state.bootstrap?.fx_rates || []) rates[r.currency] = r.rate_per_usd;
    if (rates[oldCurr] && rates[state.currency]) {
      const usd = state.budgetNative / rates[oldCurr];
      const converted = usd * rates[state.currency];
      state.budgetNative = state.currency === "INR" ? Math.round(converted / 1000) * 1000 : Math.round(converted / 50) * 50;
    }
    state.autoResults = null;
    await refreshBootstrap();
    await refreshAnalysis();
    renderActiveTab();
    toast(`Switched region to ${state.region} (${state.currency})`, "info");
  });

  document.getElementById("usedModeToggle").addEventListener("change", async (e) => {
    state.usedMode = e.target.checked;
    await refreshAnalysis();
    if (state.activeTab === "catalog") loadAndRenderCatalog(handlers);
    toast(state.usedMode ? "Used-market pricing enabled" : "New retail pricing enabled", "info");
  });

  document.getElementById("themeToggleBtn").addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", state.theme);
  });

  document.getElementById("hudBudgetBtn").addEventListener("click", () => {
    openModal(
      "Set Target Budget",
      `
        <div class="field">
          <label>Budget (${state.currency})</label>
          <input class="input mono strong" id="modalBudgetVal" type="number" step="500" value="${state.budgetNative}" style="font-size:18px" />
        </div>
        <div class="row-wrap" style="justify-content:flex-end">
          <button class="btn btn-sm" id="mbCancel">Cancel</button>
          <button class="btn btn-primary btn-sm" id="mbSave">Update Budget</button>
        </div>
      `
    );
    document.getElementById("mbCancel")?.addEventListener("click", closeModal);
    document.getElementById("mbSave")?.addEventListener("click", () => {
      const v = Number(document.getElementById("modalBudgetVal").value || 0);
      if (v > 0) {
        state.budgetNative = v;
        updateHud();
        if (state.activeTab === "autobuilder") renderAutoBuilder(handlers);
      }
      closeModal();
    });
  });

  document.getElementById("quickSyncBtn").addEventListener("click", () => {
    if (state.backendMode === "static") {
      connectLocalEngine(true);
    } else {
      triggerLiveSync({ region: state.region });
    }
  });

  // Detect local server, hybrid local RigForge.exe (127.0.0.1:8765), or static snapshot mode
  await detectBackendMode(false);

  // Boot app with latest saved build or live dynamic preset (never hard-coded seed IDs)
  await refreshBootstrap();
  const builds = state.bootstrap?.builds || [];
  const dynamicPresets = state.presets?.available ? state.presets.presets || [] : [];
  const starter = builds[0] || null;
  if (starter) {
    state.buildId = starter.id;
    state.buildName = starter.name;
    state.budgetNative = starter.budget_native;
    state.useCase = starter.use_case;
    state.parts = starter.parts || {};
    state.checklist = starter.checklist || {};
  } else if (dynamicPresets.length > 0) {
    const pick = dynamicPresets[1] || dynamicPresets[0];
    state.buildId = null;
    state.buildName = pick.name;
    state.budgetNative = pick.budget_native;
    state.useCase = pick.use_case;
    state.parts = structuredClone(pick.parts || {});
    state.checklist = {};
  }
  await refreshAnalysis();
  renderBuilder(handlers);
}

init().catch((err) => {
  console.error(err);
  toast(`Startup error: ${err.message}`, "err");
});
