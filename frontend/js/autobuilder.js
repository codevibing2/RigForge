// Smart Budget Auto-Builder & Upgrade Path Advisor

import { api, escapeHtml, formatMoney, formatShortBudget, state, toast } from "./api.js";

const USE_CASES = [
  { id: "1080p_esports", label: "1080p Esports", sub: "Max Valorant / CS2 FPS" },
  { id: "1440p_gaming", label: "1440p AAA Gaming", sub: "Sweet-spot visuals & FPS" },
  { id: "4k_gaming", label: "4K Ultra + RT", sub: "High-VRAM flagship rigs" },
  { id: "ai_llm", label: "Local AI / LLM", sub: "CUDA + max VRAM focus" },
  { id: "video_3d", label: "Video & 3D Render", sub: "Balanced multi-core + GPU" },
  { id: "silent_workstation", label: "Quiet Workstation", sub: "Low noise & strong CPU" },
  { id: "sff_itx", label: "Compact SFF / ITX", sub: "Mini-ITX + SFX build" },
  { id: "budget_entry", label: "Starter Value PC", sub: "Max FPS per rupee/dollar" },
];

const BUDGET_PRESETS = {
  INR: [55000, 80000, 120000, 160000, 220000, 320000],
  USD: [650, 1000, 1400, 1800, 2500, 3500],
  GBP: [550, 850, 1200, 1600, 2200, 3000],
  EUR: [600, 950, 1300, 1750, 2400, 3300],
};

const ALLOC_COLORS = {
  gpu: "#38bdf8",
  cpu: "#a855f7",
  motherboard: "#10b981",
  ram: "#f59e0b",
  storage: "#06b6d4",
  psu: "#64748b",
  case: "#ec4899",
  cooler: "#22d3ee",
  monitor: "#84cc16",
};

const localPrefs = {
  useCase: "1440p_gaming",
  gpuVsCpu: 62,
  quietThermals: 50,
  futureProof: 55,
  aesthetics: 35,
  cpuBrand: "any",
  gpuBrand: "any",
  aesthetic: "any",
  inStockOnly: true,
  includeMonitor: false,
  includePeripherals: false,
  honorLocks: true,
};

export function renderAutoBuilder(handlers) {
  const panel = document.getElementById("panel-autobuilder");
  const totalCatalogParts = Number(state.bootstrap?.total_parts ?? 0);
  const syncStatus = state.bootstrap?.sync_status || {};
  const isSyncRunning = Boolean(syncStatus.running);

  if (totalCatalogParts === 0) {
    panel.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Smart Budget Auto-Builder</div>
            <div class="muted" style="font-size:12px">Generates 3 compatible rigs exclusively from live-synced store listings</div>
          </div>
          <span class="pill pill-info">${escapeHtml(state.region)} · ${escapeHtml(state.currency)}</span>
        </div>

        <div style="text-align:center;padding:42px 24px;max-width:560px;margin:0 auto">
          <div style="font-size:32px;margin-bottom:10px">⚡</div>
          <h3 style="margin:0 0 8px">Sync stores to populate presets &amp; Auto-Builder</h3>
          <p class="muted" style="font-size:13px;line-height:1.55;margin:0 0 20px">
            Your catalog currently has 0 synced parts. Sync stores to populate presets and unlock the Auto-Builder for ${escapeHtml(state.region)} using real in-stock components with verified store URLs.
          </p>
          <div class="row-wrap" style="justify-content:center;gap:10px">
            <button class="btn btn-primary" id="abSyncLiveNowBtn" ${isSyncRunning ? "disabled" : ""}>
              ${isSyncRunning ? `Syncing Live Stores (${syncStatus.completed_stores || 0}/${syncStatus.total_stores || 0})…` : "↻ Sync Live Stores Now"}
            </button>
            <button class="btn" id="abOpenStoresBtn">Open Live Stores</button>
          </div>
        </div>
      </div>
    `;
    panel.querySelector("#abSyncLiveNowBtn")?.addEventListener("click", () => {
      handlers.triggerLiveSync({ region: state.region });
    });
    panel.querySelector("#abOpenStoresBtn")?.addEventListener("click", () => handlers.switchTab("stores"));
    return;
  }

  const presets = BUDGET_PRESETS[state.currency] || BUDGET_PRESETS.USD;
  const lockedCount = Object.values(state.parts).filter((v) => v && v.locked).length;
  const upgrades = state.analysis?.upgrades || [];

  const presetsData = state.presets || state.bootstrap?.presets || { available: false, message: "Sync stores to populate presets", presets: [] };
  const livePresetsHtml = presetsData.available && (presetsData.presets || []).length
    ? `
      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <div>
            <div class="card-title">Live Dynamic Preset Builds</div>
            <div class="muted" style="font-size:12px">Generated dynamically from best-value live-synced ${escapeHtml(state.region)} store listings</div>
          </div>
          <span class="pill pill-ok">Live Priced</span>
        </div>
        <div class="grid-4" style="gap:10px">
          ${presetsData.presets
            .map(
              (pr, idx) => `
              <div class="store-card">
                <div class="row-wrap" style="justify-content:space-between">
                  <span class="pill pill-sm pill-info">${escapeHtml(pr.resolution || "1440p")}</span>
                  <span class="mono strong" style="color:var(--ok)">${formatMoney(pr.total_price, pr.currency)}</span>
                </div>
                <div style="font-weight:700;font-size:13px">${escapeHtml(pr.name)}</div>
                <div class="muted" style="font-size:11.5px">${escapeHtml(pr.description || "")}</div>
                <div class="muted" style="font-size:11px;line-height:1.45;margin:4px 0">
                  ${pr.summary?.cpu ? `<div><strong>CPU:</strong> ${escapeHtml(pr.summary.cpu.slice(0, 38))}</div>` : ""}
                  ${pr.summary?.gpu ? `<div><strong>GPU:</strong> ${escapeHtml(pr.summary.gpu.slice(0, 38))}</div>` : ""}
                </div>
                <div class="row-wrap" style="justify-content:space-between;margin-top:auto">
                  <span class="mono muted" style="font-size:11px">~${Math.round(pr.avg_fps?.[pr.resolution] || pr.avg_fps?.active || 0)} FPS</span>
                  <button class="btn btn-sm btn-primary" data-load-preset="${idx}">Load Preset</button>
                </div>
              </div>`
            )
            .join("")}
        </div>
      </div>
    `
    : `
      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <div>
            <div class="card-title">Live Dynamic Preset Builds</div>
            <div class="muted" style="font-size:12px">${escapeHtml(presetsData.message || "Sync stores to populate presets")}</div>
          </div>
          <button class="btn btn-sm btn-primary" id="abPresetSyncBtn" ${isSyncRunning ? "disabled" : ""}>
            ${isSyncRunning ? "Syncing…" : "↻ Sync Stores"}
          </button>
        </div>
        ${
          (presetsData.missing_categories || []).length
            ? `<div class="muted" style="font-size:12px">Missing live desktop inventory in: <strong>${escapeHtml(presetsData.missing_categories.join(", "))}</strong></div>`
            : ""
        }
      </div>
    `;

  const resultsHtml = state.autoResults
    ? `
      <div style="margin-top:16px">
        <div class="row-wrap" style="justify-content:space-between;margin-bottom:10px">
          <h3>Generated Builds for ${formatMoney(state.autoResults.budget, state.autoResults.currency)} · ${escapeHtml(state.autoResults.use_case_label)}</h3>
          <span class="muted" style="font-size:12px">Click any variant to load it into the PC Builder</span>
        </div>
        ${
          state.autoResults.partial_catalog && (state.autoResults.missing_categories || []).length
            ? `<div class="issue-item warning" style="margin-bottom:12px">
                 <div class="issue-title">⚠️ Partial Live Catalog (${escapeHtml(state.autoResults.missing_categories.join(", "))} missing)</div>
                 <div class="issue-detail">Auto-Builder generated compatible partial rigs from available synced categories. Sync additional stores to fill empty categories.</div>
               </div>`
            : ""
        }
        <div class="grid-3">
          ${state.autoResults.variants
            .map((v, idx) => {
              const allocSegments = (v.allocation || [])
                .map((a) => `<div style="width:${a.percent}%;background:${ALLOC_COLORS[a.slot] || "#64748b"}" title="${escapeHtml(a.slot.toUpperCase())}: ${a.percent}% (${formatMoney(a.price, v.currency)})"></div>`)
                .join("");
              const partLines = ["cpu", "gpu", "motherboard", "ram", "storage", "psu", "case", "cooler", "monitor"]
                .filter((sl) => v.resolved_parts?.[sl])
                .map(
                  (sl) => `
                  <div class="variant-part-line">
                    <span class="muted" style="min-width:60px">${sl.toUpperCase()}</span>
                    <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(v.resolved_parts[sl].name)}</span>
                    <span class="mono">${formatMoney(v.resolved_parts[sl].best_price, v.currency)}</span>
                  </div>`
                )
                .join("");
              const missingNotice = (v.missing_slots || []).length
                ? `<div class="muted" style="font-size:11px;color:var(--warn)">Missing live stock: ${escapeHtml(v.missing_slots.join(", "))}</div>`
                : "";
              const fpsActive = v.performance?.avg_fps?.[v.performance.resolution] || v.performance?.avg_fps?.active || 0;
              return `
                <div class="variant-card ${idx === 0 ? "featured" : ""}">
                  <div class="row-wrap" style="justify-content:space-between">
                    <span class="pill ${idx === 0 ? "pill-info" : idx === 1 ? "pill-accent" : "pill-ok"}">${escapeHtml(v.title)}</span>
                    <span class="pill ${v.compatibility.error_count === 0 ? "pill-ok" : "pill-err"}">${v.compatibility.error_count === 0 ? "Compatible" : `${v.compatibility.error_count} err`}</span>
                  </div>
                  <div class="muted" style="font-size:12px">${escapeHtml(v.tagline)}</div>
                  <div class="row-wrap" style="justify-content:space-between;align-items:baseline">
                    <div class="mono strong" style="font-size:22px">${formatMoney(v.total_price, v.currency)}</div>
                    <span class="mono" style="font-size:11.5px;color:${v.within_budget ? "var(--ok)" : "var(--warn)"}">
                      ${v.remaining >= 0 ? `${formatMoney(v.remaining, v.currency)} left` : `${formatMoney(Math.abs(v.remaining), v.currency)} over`}
                    </span>
                  </div>

                  <div class="grid-3" style="gap:6px">
                    <div class="mini-stat">
                      <div class="mini-stat-label">${escapeHtml(v.performance.resolution)} Avg</div>
                      <div class="mini-stat-val">${Math.round(fpsActive)} FPS</div>
                    </div>
                    <div class="mini-stat">
                      <div class="mini-stat-label">Peak Load</div>
                      <div class="mini-stat-val">${v.compatibility.power.gaming_load_w}W</div>
                    </div>
                    <div class="mini-stat">
                      <div class="mini-stat-label">Theme</div>
                      <div class="mini-stat-val" style="font-size:10.5px">${escapeHtml((v.compatibility.aesthetics.dominant_theme || "Mix").split(" ")[0])}</div>
                    </div>
                  </div>

                  <div class="alloc-bar" title="Budget allocation by part">${allocSegments}</div>
                  <div class="variant-parts">${partLines || '<div class="muted" style="font-size:12px">No synced components available for this tier.</div>'}</div>
                  ${missingNotice}
                  <button class="btn btn-primary" data-load-variant="${idx}" style="margin-top:auto" ${Object.keys(v.parts_payload || {}).length === 0 ? "disabled" : ""}>Load Into Builder</button>
                </div>
              `;
            })
            .join("")}
        </div>
      </div>
    `
    : "";

  const upgradeHtml = upgrades.length
    ? `
      <div class="card" style="margin-top:16px">
        <div class="card-header">
          <div>
            <div class="card-title">Upgrade Path Advisor (Current Build)</div>
            <div class="muted" style="font-size:12px">Highest-ROI upgrades detected from your active build</div>
          </div>
        </div>
        <div class="grid-3">
          ${upgrades
            .map(
              (u, i) => `
              <div class="store-card">
                <div class="row-wrap" style="justify-content:space-between">
                  <span class="pill pill-info">${escapeHtml(u.tier)}</span>
                  <span class="mono strong" style="color:var(--ok)">${u.delta_cost >= 0 ? "+" : ""}${formatMoney(u.delta_cost, u.currency)}</span>
                </div>
                <div style="font-size:12px" class="muted">From: ${escapeHtml(u.current_name)}</div>
                <div style="font-weight:700;font-size:13px">→ ${escapeHtml(u.target_part.name)}</div>
                <div style="font-size:12px" class="muted">${escapeHtml(u.note)}</div>
                <button class="btn btn-sm btn-primary" data-apply-upgrade="${i}" style="margin-top:auto">Apply Upgrade</button>
              </div>`
            )
            .join("")}
        </div>
      </div>
    `
    : "";

  panel.innerHTML = `
    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">Smart Budget Auto-Builder</div>
          <div class="muted" style="font-size:12px">Set a budget &amp; workload — generates 3 fully compatible rigs from live catalog prices</div>
        </div>
        <span class="pill pill-info">${escapeHtml(state.region)} · ${escapeHtml(state.currency)}${state.usedMode ? " · USED MODE" : ""}</span>
      </div>

      <div class="grid-2" style="gap:18px">
        <div style="display:flex;flex-direction:column;gap:12px">
          <div class="field">
            <label>Target Budget (${state.currency})</label>
            <div class="row-wrap">
              <input class="input mono strong" id="autoBudgetInput" type="number" step="500" value="${state.budgetNative}" style="font-size:18px;width:190px" />
              <div class="row-wrap" style="gap:5px">
                ${presets.map((p) => `<button class="btn btn-xs ${Number(state.budgetNative) === p ? "btn-primary" : ""}" data-budget-preset="${p}">${formatShortBudget(p)}</button>`).join("")}
              </div>
            </div>
          </div>

          <div class="field">
            <label>Use Case Profile</label>
            <div class="usecase-grid">
              ${USE_CASES.map(
                (uc) => `
                <div class="usecase-card ${localPrefs.useCase === uc.id ? "active" : ""}" data-uc="${uc.id}">
                  <div class="usecase-title">${escapeHtml(uc.label)}</div>
                  <div class="usecase-sub">${escapeHtml(uc.sub)}</div>
                </div>`
              ).join("")}
            </div>
          </div>
        </div>

        <div style="display:flex;flex-direction:column;gap:10px">
          <div class="grid-2">
            <div class="slider-row">
              <label><span>CPU ↔ GPU Focus</span><span class="mono">${localPrefs.gpuVsCpu}% GPU</span></label>
              <input type="range" min="25" max="85" id="slGpuCpu" value="${localPrefs.gpuVsCpu}" />
            </div>
            <div class="slider-row">
              <label><span>Quiet &amp; Thermals</span><span class="mono">${localPrefs.quietThermals}%</span></label>
              <input type="range" min="0" max="100" id="slQuiet" value="${localPrefs.quietThermals}" />
            </div>
            <div class="slider-row">
              <label><span>Future-Proofing</span><span class="mono">${localPrefs.futureProof}%</span></label>
              <input type="range" min="0" max="100" id="slFuture" value="${localPrefs.futureProof}" />
            </div>
            <div class="slider-row">
              <label><span>Aesthetic Cohesion</span><span class="mono">${localPrefs.aesthetics}%</span></label>
              <input type="range" min="0" max="100" id="slAesthetic" value="${localPrefs.aesthetics}" />
            </div>
          </div>

          <div class="grid-3">
            <div class="field">
              <label>CPU Brand</label>
              <select class="select" id="abCpuBrand">
                <option value="any" ${localPrefs.cpuBrand === "any" ? "selected" : ""}>Any</option>
                <option value="AMD" ${localPrefs.cpuBrand === "AMD" ? "selected" : ""}>AMD Ryzen</option>
                <option value="Intel" ${localPrefs.cpuBrand === "Intel" ? "selected" : ""}>Intel Core</option>
              </select>
            </div>
            <div class="field">
              <label>GPU Brand</label>
              <select class="select" id="abGpuBrand">
                <option value="any" ${localPrefs.gpuBrand === "any" ? "selected" : ""}>Any</option>
                <option value="NVIDIA" ${localPrefs.gpuBrand === "NVIDIA" ? "selected" : ""}>NVIDIA RTX</option>
                <option value="AMD" ${localPrefs.gpuBrand === "AMD" ? "selected" : ""}>AMD Radeon</option>
                <option value="Intel" ${localPrefs.gpuBrand === "Intel" ? "selected" : ""}>Intel Arc</option>
              </select>
            </div>
            <div class="field">
              <label>Aesthetic Theme</label>
              <select class="select" id="abTheme">
                <option value="any" ${localPrefs.aesthetic === "any" ? "selected" : ""}>Any Style</option>
                <option value="white" ${localPrefs.aesthetic === "white" ? "selected" : ""}>All-White</option>
                <option value="black" ${localPrefs.aesthetic === "black" ? "selected" : ""}>Stealth Black</option>
                <option value="rgb" ${localPrefs.aesthetic === "rgb" ? "selected" : ""}>RGB Showcase</option>
                <option value="wood" ${localPrefs.aesthetic === "wood" ? "selected" : ""}>Wood / Minimal</option>
                <option value="sff" ${localPrefs.aesthetic === "sff" ? "selected" : ""}>Compact SFF</option>
              </select>
            </div>
          </div>

          <div class="row-wrap" style="margin-top:4px">
            <label class="toggle-chip"><input type="checkbox" id="abInStock" ${localPrefs.inStockOnly ? "checked" : ""} /> In-Stock Only</label>
            <label class="toggle-chip"><input type="checkbox" id="abMonitor" ${localPrefs.includeMonitor ? "checked" : ""} /> Include Monitor</label>
            <label class="toggle-chip"><input type="checkbox" id="abPeriph" ${localPrefs.includePeripherals ? "checked" : ""} /> Peripherals</label>
            <label class="toggle-chip"><input type="checkbox" id="abLocks" ${localPrefs.honorLocks ? "checked" : ""} /> Keep Locked (${lockedCount})</label>
            <div class="spacer"></div>
            <button class="btn btn-primary" id="generateBuildsBtn">⚡ Generate 3 Builds</button>
          </div>
        </div>
      </div>
    </div>

    ${resultsHtml}
    ${livePresetsHtml}
    ${upgradeHtml}
  `;

  // Wire events
  panel.querySelectorAll("[data-budget-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.budgetNative = Number(btn.dataset.budgetPreset);
      document.getElementById("autoBudgetInput").value = state.budgetNative;
      handlers.updateHud();
      renderAutoBuilder(handlers);
    });
  });
  panel.querySelector("#autoBudgetInput")?.addEventListener("change", (e) => {
    state.budgetNative = Math.max(100, Number(e.target.value || state.budgetNative));
    handlers.updateHud();
  });
  panel.querySelectorAll("[data-uc]").forEach((card) => {
    card.addEventListener("click", () => {
      localPrefs.useCase = card.dataset.uc;
      renderAutoBuilder(handlers);
    });
  });
  const bindRange = (id, key) => {
    panel.querySelector(id)?.addEventListener("input", (e) => {
      localPrefs[key] = Number(e.target.value);
      e.target.previousElementSibling.querySelector(".mono").textContent =
        key === "gpuVsCpu" ? `${localPrefs[key]}% GPU` : `${localPrefs[key]}%`;
    });
  };
  bindRange("#slGpuCpu", "gpuVsCpu");
  bindRange("#slQuiet", "quietThermals");
  bindRange("#slFuture", "futureProof");
  bindRange("#slAesthetic", "aesthetics");

  panel.querySelector("#abCpuBrand")?.addEventListener("change", (e) => (localPrefs.cpuBrand = e.target.value));
  panel.querySelector("#abGpuBrand")?.addEventListener("change", (e) => (localPrefs.gpuBrand = e.target.value));
  panel.querySelector("#abTheme")?.addEventListener("change", (e) => (localPrefs.aesthetic = e.target.value));
  panel.querySelector("#abInStock")?.addEventListener("change", (e) => (localPrefs.inStockOnly = e.target.checked));
  panel.querySelector("#abMonitor")?.addEventListener("change", (e) => (localPrefs.includeMonitor = e.target.checked));
  panel.querySelector("#abPeriph")?.addEventListener("change", (e) => (localPrefs.includePeripherals = e.target.checked));
  panel.querySelector("#abLocks")?.addEventListener("change", (e) => (localPrefs.honorLocks = e.target.checked));

  panel.querySelector("#generateBuildsBtn")?.addEventListener("click", async () => {
    const budget = Math.max(100, Number(document.getElementById("autoBudgetInput").value || state.budgetNative));
    state.budgetNative = budget;
    const lockedParts = {};
    if (localPrefs.honorLocks) {
      for (const [sl, entry] of Object.entries(state.parts)) {
        if (entry && entry.locked && entry.part_id) lockedParts[sl] = entry.part_id;
      }
    }
    const btn = document.getElementById("generateBuildsBtn");
    btn.disabled = true;
    btn.textContent = "Optimizing…";
    try {
      const res = await api("/api/autobuild", {
        method: "POST",
        body: {
          budget,
          region: state.region,
          currency: state.currency,
          use_case: localPrefs.useCase,
          priorities: {
            gpu_vs_cpu: localPrefs.gpuVsCpu,
            quiet_thermals: localPrefs.quietThermals,
            future_proof: localPrefs.futureProof,
            aesthetics: localPrefs.aesthetics,
          },
          constraints: {
            cpu_brand: localPrefs.cpuBrand,
            gpu_brand: localPrefs.gpuBrand,
            aesthetic: localPrefs.aesthetic,
            in_stock_only: localPrefs.inStockOnly,
            used_mode: state.usedMode,
            include_monitor: localPrefs.includeMonitor,
            include_peripherals: localPrefs.includePeripherals,
            locked_parts: lockedParts,
          },
        },
      });
      state.autoResults = res;
      state.useCase = localPrefs.useCase;
      renderAutoBuilder(handlers);
      toast("Generated 3 optimized PC builds!", "ok");
    } catch (err) {
      toast(`Auto-builder failed: ${err.message}`, "err");
    } finally {
      const b = document.getElementById("generateBuildsBtn");
      if (b) {
        b.disabled = false;
        b.textContent = "⚡ Generate 3 Builds";
      }
    }
  });

  panel.querySelector("#abPresetSyncBtn")?.addEventListener("click", () => {
    handlers.triggerLiveSync({ region: state.region });
  });

  panel.querySelectorAll("[data-load-preset]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pr = presetsData.presets?.[Number(btn.dataset.loadPreset)];
      if (!pr) return;
      btn.disabled = true;
      const ok = await handlers.loadDynamicPreset(pr);
      if (!ok) btn.disabled = false;
    });
  });

  panel.querySelectorAll("[data-load-variant]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const v = state.autoResults.variants[Number(btn.dataset.loadVariant)];
      if (!v) return;
      const snapshot = {
        buildId: state.buildId,
        buildName: state.buildName,
        parts: structuredClone(state.parts),
        checklist: structuredClone(state.checklist),
      };
      btn.disabled = true;
      state.buildId = null;
      state.buildName = `${formatShortBudget(v.budget, v.currency)} ${v.title}`;
      state.parts = structuredClone(v.parts_payload);
      state.checklist = {};
      const ok = await handlers.refreshAnalysis();
      if (!ok) {
        Object.assign(state, snapshot);
        btn.disabled = false;
        return;
      }
      handlers.switchTab("builder");
      toast(`Loaded "${v.title}" into PC Builder`, "ok");
    });
  });

  panel.querySelectorAll("[data-apply-upgrade]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const u = upgrades[Number(btn.dataset.applyUpgrade)];
      if (!u) return;
      const hadPrev = Object.prototype.hasOwnProperty.call(state.parts, u.slot);
      const prevPart = hadPrev ? structuredClone(state.parts[u.slot]) : undefined;
      const wasLocked = Boolean(prevPart?.locked);
      const origText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "Applying…";
      state.parts[u.slot] = {
        part_id: u.target_part.id,
        store_id: u.target_part.best_store_id || "",
        locked: wasLocked,
      };
      const ok = await handlers.refreshAnalysis();
      if (ok) {
        toast(`Upgraded ${u.slot.toUpperCase()} to ${u.target_part.name}`, "ok");
      } else {
        if (hadPrev) state.parts[u.slot] = prevPart;
        else delete state.parts[u.slot];
        btn.disabled = false;
        btn.textContent = origText;
      }
    });
  });
}
