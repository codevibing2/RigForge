// PC Builder workspace, interactive SVG case clearance blueprint & multi-store cart optimizer

import {
  SLOT_ORDER,
  api,
  closeModal,
  colorHex,
  escapeHtml,
  formatMoney,
  openModal,
  partSpecChips,
  safeUrl,
  state,
  toast,
} from "./api.js";

function renderCaseBlueprintSvg(compat, resolvedMap) {
  const c = compat?.clearances || {};
  const power = compat?.power || {};
  const therm = compat?.thermals_acoustics || {};
  const caseName = resolvedMap.case?.name || "Standard Mid-Tower";
  const gpuLen = c.gpu_length_mm || 0;
  const maxGpu = c.case_max_gpu_mm || 380;
  const gpuRatio = Math.min(1.06, gpuLen / Math.max(maxGpu, 1));
  const gpuBarW = Math.round(gpuRatio * 155);
  const gpuColor = c.gpu_fit === "fail" ? "#ef4444" : c.gpu_fit === "tight" ? "#f59e0b" : "#38bdf8";

  const coolerType = c.cooler_type || "Air";
  const radSize = c.rad_size_mm || 0;
  const coolerH = c.cooler_height_mm || 0;
  const maxCooler = c.case_max_cooler_mm || 170;
  const radColor = c.rad_fit === "fail" ? "#ef4444" : "#22d3ee";
  const airColor = c.cooler_fit === "fail" ? "#ef4444" : c.cooler_fit === "tight" ? "#f59e0b" : "#10b981";
  const moboColor = c.mobo_fit === "fail" ? "#ef4444" : "#334155";
  const psuColor = c.psu_fit === "fail" ? "#ef4444" : "#475569";

  const loadPct = power.selected_psu_w
    ? Math.min(100, Math.round((power.gaming_load_w / Math.max(power.selected_psu_w, 1)) * 100))
    : 0;
  const loadColor = loadPct > 88 ? "#ef4444" : loadPct > 74 ? "#f59e0b" : "#10b981";

  return `
    <div class="blueprint-wrap">
      <svg viewBox="0 0 340 210" width="100%" aria-label="Case clearance and airflow blueprint">
        <defs>
          <pattern id="bpGrid" width="16" height="16" patternUnits="userSpaceOnUse">
            <path d="M 16 0 L 0 0 0 16" fill="none" stroke="rgba(148,163,184,0.09)" stroke-width="0.6"/>
          </pattern>
          <marker id="arrowBlue" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#38bdf8"/>
          </marker>
          <marker id="arrowWarm" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#f59e0b"/>
          </marker>
        </defs>

        <rect x="0" y="0" width="340" height="210" rx="8" fill="url(#bpGrid)"/>

        <!-- Outer Case Chassis -->
        <rect x="34" y="18" width="248" height="170" rx="8" fill="rgba(15,23,42,0.55)" stroke="#475569" stroke-width="2"/>
        <!-- Front Mesh Intake Bars -->
        <line x1="278" y1="32" x2="278" y2="152" stroke="#38bdf8" stroke-width="2.5" stroke-dasharray="6 4"/>
        <!-- Rear Exhaust -->
        <rect x="30" y="42" width="6" height="34" rx="2" fill="#f59e0b" opacity="0.75"/>

        <!-- Top AIO Radiator if selected -->
        ${coolerType === "AIO" && radSize > 0 ? `
          <rect x="58" y="24" width="${radSize >= 360 ? 185 : radSize >= 280 ? 148 : 122}" height="15" rx="3" fill="${radColor}" fill-opacity="0.28" stroke="${radColor}" stroke-width="1.5"/>
          <text x="150" y="34" fill="${radColor}" font-size="8.5" font-family="monospace" text-anchor="middle">${radSize}mm AIO RAD (${c.rad_fit === "fail" ? "NO FIT" : "OK"})</text>
        ` : `
          <line x1="100" y1="12" x2="100" y2="4" stroke="#f59e0b" stroke-width="1.4" marker-end="url(#arrowWarm)"/>
          <line x1="155" y1="12" x2="155" y2="4" stroke="#f59e0b" stroke-width="1.4" marker-end="url(#arrowWarm)"/>
        `}

        <!-- Motherboard PCB -->
        <rect x="52" y="46" width="110" height="102" rx="4" fill="${moboColor}" fill-opacity="0.4" stroke="#64748b" stroke-width="1.2"/>
        <text x="58" y="59" fill="#94a3b8" font-size="8" font-family="monospace">${escapeHtml(c.mobo_form_factor || "MOBO")}</text>

        <!-- CPU + Cooler Block -->
        <rect x="82" y="64" width="38" height="34" rx="4" fill="${coolerType === "Air" ? airColor : "#0ea5e9"}" fill-opacity="0.3" stroke="${coolerType === "Air" ? airColor : "#0ea5e9"}" stroke-width="1.5"/>
        <text x="101" y="83" fill="#e2e8f0" font-size="8" font-family="monospace" text-anchor="middle">${coolerType === "Air" && coolerH ? `${coolerH}mm` : "CPU"}</text>

        <!-- RAM sticks -->
        <rect x="130" y="63" width="5" height="34" rx="1" fill="${c.ram_fit === "tight" ? "#f59e0b" : "#a855f7"}"/>
        <rect x="139" y="63" width="5" height="34" rx="1" fill="${c.ram_fit === "tight" ? "#f59e0b" : "#a855f7"}"/>

        <!-- GPU Horizontal Bar (scaled to case max_gpu_mm) -->
        ${gpuLen > 0 ? `
          <rect x="56" y="114" width="${gpuBarW}" height="24" rx="4" fill="${gpuColor}" fill-opacity="0.28" stroke="${gpuColor}" stroke-width="1.6"/>
          <text x="${56 + Math.min(gpuBarW, 145) / 2}" y="129" fill="#f8fafc" font-size="8.5" font-family="monospace" text-anchor="middle">GPU ${gpuLen}mm</text>
          <!-- Margin dimension line -->
          <line x1="56" y1="145" x2="270" y2="145" stroke="#64748b" stroke-width="0.9" stroke-dasharray="3 2"/>
          <text x="268" y="143" fill="${gpuColor}" font-size="8" font-family="monospace" text-anchor="end">max ${maxGpu}mm</text>
        ` : `
          <rect x="56" y="114" width="120" height="22" rx="4" fill="none" stroke="#475569" stroke-dasharray="4 3"/>
          <text x="116" y="128" fill="#64748b" font-size="8.5" font-family="monospace" text-anchor="middle">No GPU Selected</text>
        `}

        <!-- PSU Shroud -->
        <rect x="42" y="156" width="232" height="26" rx="4" fill="rgba(30,41,59,0.7)" stroke="${psuColor}" stroke-width="1.2"/>
        <rect x="48" y="160" width="68" height="18" rx="3" fill="${psuColor}" fill-opacity="0.5"/>
        <text x="82" y="172" fill="#e2e8f0" font-size="8" font-family="monospace" text-anchor="middle">${power.selected_psu_w ? `${power.selected_psu_w}W` : "PSU"}</text>
        <rect x="128" y="164" width="136" height="9" rx="4" fill="#0f172a" stroke="#334155" stroke-width="0.8"/>
        <rect x="128" y="164" width="${Math.round((loadPct / 100) * 136)}" height="9" rx="4" fill="${loadColor}"/>
        <text x="264" y="161" fill="#94a3b8" font-size="7.5" font-family="monospace" text-anchor="end">PSU Load ${loadPct}%</text>

        <!-- Airflow intake arrows -->
        <line x1="308" y1="68" x2="284" y2="68" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arrowBlue)"/>
        <line x1="308" y1="98" x2="284" y2="98" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arrowBlue)"/>
        <line x1="308" y1="128" x2="284" y2="128" stroke="#38bdf8" stroke-width="1.6" marker-end="url(#arrowBlue)"/>
        <line x1="26" y1="59" x2="8" y2="59" stroke="#f59e0b" stroke-width="1.6" marker-end="url(#arrowWarm)"/>

        <text x="158" y="203" fill="#94a3b8" font-size="8.5" font-family="monospace" text-anchor="middle">${escapeHtml(caseName.slice(0, 42))}</text>
      </svg>

      <div class="blueprint-stats">
        <div class="mini-stat">
          <div class="mini-stat-label">CPU Temp</div>
          <div class="mini-stat-val">${therm.estimated_cpu_temp_c || "—"}°C</div>
        </div>
        <div class="mini-stat">
          <div class="mini-stat-label">Noise Est.</div>
          <div class="mini-stat-val">${therm.estimated_noise_dba || "—"} dBA</div>
        </div>
        <div class="mini-stat">
          <div class="mini-stat-label">Airflow</div>
          <div class="mini-stat-val">${therm.airflow_grade || "—"} Grade</div>
        </div>
      </div>
    </div>
  `;
}

export function renderBuilder(handlers) {
  const panel = document.getElementById("panel-builder");
  const analysis = state.analysis;
  const resolvedItems = analysis?.resolved_items || [];
  const compat = analysis?.compatibility || { status: "ok", score: 100, issues: [], clearances: {}, power: {}, aesthetics: {} };
  const cart = analysis?.cart || { split: { total: 0, subtotal: 0, shipping: 0, discount: 0, tax: 0, stores: [], store_count: 0 }, single_stores: [], savings_vs_best_single: 0 };

  const itemBySlot = {};
  const extraStorageItems = [];
  const resolvedMap = {};
  for (const it of resolvedItems) {
    if (it.slot === "extra_storage") {
      extraStorageItems.push(it);
    } else {
      itemBySlot[it.slot] = it;
      resolvedMap[it.slot] = it.part;
    }
  }

  // Track which slots have errors/warnings
  const slotSeverity = {};
  for (const iss of compat.issues || []) {
    for (const sl of iss.affected_slots || []) {
      if (iss.severity === "error") slotSeverity[sl] = "error";
      else if (iss.severity === "warning" && slotSeverity[sl] !== "error") slotSeverity[sl] = "warning";
    }
  }

  const renderSlotRow = (slotKey, label, hint, item, extraIndex = null) => {
    const isLocked = extraIndex === null && Boolean(state.parts[slotKey]?.locked);
    const sev = slotSeverity[slotKey];
    const rowCls = !item ? "slot-row empty" : `slot-row ${sev === "error" ? "has-error" : sev === "warning" ? "has-warning" : ""}`;

    if (!item) {
      return `
        <div class="${rowCls}">
          <div class="slot-label">
            <span class="slot-name">${escapeHtml(label)}</span>
            <span class="slot-tag">${escapeHtml(hint)}</span>
          </div>
          <div class="muted" style="font-size:12.5px">No component selected</div>
          <div></div>
          <div class="slot-price muted">—</div>
          <div class="slot-actions">
            <button class="btn btn-primary btn-xs" data-pick-slot="${slotKey}" data-extra-idx="${extraIndex ?? ""}">+ Add</button>
          </div>
        </div>
      `;
    }

    const p = item.part;
    const isNoLive = Boolean(item.no_live_listing || item.missing_from_catalog || item.selected_store_name === "No live listing");
    const isMissingCatalog = Boolean(item.missing_from_catalog || p.missing_from_catalog);
    const chips = partSpecChips(p)
      .slice(0, 4)
      .map((c) => `<span class="spec-chip">${escapeHtml(c)}</span>`)
      .join("");
    const offerOptions = (item.offers || [])
      .map(
        (o) =>
          `<option value="${escapeHtml(o.store_id)}" ${o.store_id === item.selected_store_id ? "selected" : ""}>${escapeHtml(o.store_name)} · ${formatMoney(o.price)}${o.in_stock ? "" : " (OOS)"}</option>`
      )
      .join("");
    const buyUrl = safeUrl(item.url);

    return `
      <div class="${rowCls}">
        <div class="slot-label">
          <span class="slot-name">${escapeHtml(label)}</span>
          <span class="slot-tag">
            <span class="swatch" style="background:${colorHex(p.color)}"></span>${escapeHtml(p.color || "black")}
            ${
              isNoLive
                ? '<span style="color:var(--warn)"> · No live listing</span>'
                : item.in_stock
                  ? '<span style="color:var(--ok)"> · Stock</span>'
                  : '<span style="color:var(--err)"> · OOS</span>'
            }
          </span>
        </div>
        <div class="part-main">
          <div class="part-title" ${isMissingCatalog ? "" : `data-inspect-part="${escapeHtml(p.id)}"`} title="${escapeHtml(p.name)}">${escapeHtml(p.name)}</div>
          <div class="spec-chips">
            ${chips}
            ${isNoLive ? '<span class="pill pill-sm pill-warn">No live listing</span>' : ""}
            ${p.has_rgb ? '<span class="spec-chip" style="color:var(--violet)">RGB</span>' : ""}
          </div>
        </div>
        <div>
          ${
            offerOptions
              ? `<select class="compact-select" style="width:100%" data-store-slot="${slotKey}" data-extra-idx="${extraIndex ?? ""}">${offerOptions}</select>`
              : `<span class="${isNoLive ? "pill pill-sm pill-warn" : "muted"}" style="font-size:11.5px">${escapeHtml(item.selected_store_name || "No live listing")}</span>`
          }
        </div>
        <div class="slot-price">
          ${isNoLive ? '<span class="muted">—</span><div style="font-size:10px;color:var(--warn);font-weight:600">NO LIVE LISTING</div>' : formatMoney(item.effective_price)}
          ${!isNoLive && state.usedMode ? '<div style="font-size:10px;color:var(--warn);font-weight:600">USED EST.</div>' : ""}
        </div>
        <div class="slot-actions">
          ${extraIndex === null ? `<button class="btn btn-ghost btn-xs" data-lock-slot="${slotKey}" title="Lock part for Auto-Builder">${isLocked ? "🔒" : "🔓"}</button>` : ""}
          ${buyUrl ? `<a class="btn btn-ghost btn-xs" href="${escapeHtml(buyUrl)}" target="_blank" rel="noopener" title="Open store page">↗</a>` : ""}
          <button class="btn btn-xs" data-pick-slot="${slotKey}" data-extra-idx="${extraIndex ?? ""}" title="Swap part">Swap</button>
          <button class="btn btn-ghost btn-xs" data-remove-slot="${slotKey}" data-extra-idx="${extraIndex ?? ""}" title="Remove">✕</button>
        </div>
      </div>
    `;
  };

  const coreSlotsHtml = SLOT_ORDER.filter((s) => s.group === "core")
    .map((s) => renderSlotRow(s.key, s.label, s.hint, itemBySlot[s.key]))
    .join("");
  const extraStorageHtml = extraStorageItems
    .map((it, idx) => renderSlotRow("extra_storage", `Extra Drive #${idx + 1}`, "NVMe / SATA / HDD", it, idx))
    .join("");
  const extrasSlotsHtml = SLOT_ORDER.filter((s) => s.group === "extras")
    .map((s) => renderSlotRow(s.key, s.label, s.hint, itemBySlot[s.key]))
    .join("");

  const issueItemsHtml =
    compat.issues && compat.issues.length > 0
      ? compat.issues
          .map(
            (iss) => `
          <div class="issue-item ${escapeHtml(iss.severity)}">
            <div class="issue-title">${iss.severity === "error" ? "⛔" : iss.severity === "warning" ? "⚠️" : "ℹ️"} ${escapeHtml(iss.title)}</div>
            <div class="issue-detail">${escapeHtml(iss.detail)}</div>
          </div>`
          )
          .join("")
      : `<div class="issue-item" style="border-left-color:var(--ok);background:var(--ok-dim)">
           <div class="issue-title">✅ Zero Compatibility Issues</div>
           <div class="issue-detail">All selected sockets, memory types, clearances, and PSU wattage pass checks.</div>
         </div>`;

  const singleStoreHtml = (cart.single_stores || [])
    .slice(0, 3)
    .map(
      (s, i) => `
      <div class="cart-store-card ${i === 0 && s.covered === s.total_parts ? "best" : ""}">
        <div class="row-wrap" style="justify-content:space-between">
          <strong>${escapeHtml(s.store_name)}</strong>
          <span class="mono strong">${formatMoney(s.total)}</span>
        </div>
        <div class="muted" style="font-size:11.5px;margin-top:2px">
          Covers ${s.covered}/${s.total_parts} parts · Ship ${s.shipping > 0 ? formatMoney(s.shipping) : "Free"}
          ${s.delta_vs_split !== null && s.delta_vs_split > 0 ? ` · <span style="color:var(--warn)">+${formatMoney(s.delta_vs_split)} vs split</span>` : ""}
          ${s.missing?.length ? ` · Missing: ${escapeHtml(s.missing.join(", "))}` : ""}
        </div>
      </div>`
    )
    .join("");

  const splitStoresHtml = (cart.split?.stores || [])
    .map(
      (s) => `
      <div class="row-wrap" style="justify-content:space-between;font-size:12px;padding:3px 0;border-bottom:1px dashed var(--border)">
        <span>${escapeHtml(s.store_name)} <span class="muted">(${s.items.length})</span></span>
        <span class="mono">${formatMoney(s.subtotal)}${s.shipping > 0 ? ` + ${formatMoney(s.shipping)} ship` : ""}</span>
      </div>`
    )
    .join("");

  panel.innerHTML = `
    <div class="builder-grid">
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">Component Configuration</div>
            <div class="muted" style="font-size:12px">
              Theme: <strong>${escapeHtml(compat.aesthetics?.dominant_theme || "—")}</strong> (${compat.aesthetics?.cohesion_score ?? 100}% match)
              · Tier: <strong>${escapeHtml(analysis?.performance?.tier_rating || "—")}</strong>
            </div>
          </div>
          <div class="row-wrap">
            <button class="btn btn-sm" id="addExtraStorageBtn">+ Extra Drive</button>
            <button class="btn btn-sm" id="importUrlQuickBtn">Paste Store URL</button>
            <button class="btn btn-sm" id="clearBuildBtn">Clear</button>
            <button class="btn btn-primary btn-sm" id="saveBuildBtn">Save Build</button>
          </div>
        </div>

        <div class="slot-list">
          ${coreSlotsHtml}
          ${extraStorageHtml}
        </div>

        <div style="margin-top:14px">
          <button class="btn btn-ghost btn-sm" id="toggleExtrasBtn" style="width:100%;justify-content:space-between">
            <span>Monitor &amp; Peripherals (Optional)</span>
            <span>${state.showExtras ? "▾ Hide" : "▸ Show"}</span>
          </button>
          <div class="slot-list ${state.showExtras ? "" : "hidden"}" style="margin-top:8px">
            ${extrasSlotsHtml}
          </div>
        </div>

        <div class="row-wrap" style="margin-top:16px;padding-top:12px;border-top:1px solid var(--border)">
          <span class="eyebrow">Export:</span>
          <button class="btn btn-sm" data-export-fmt="markdown">Reddit / Markdown</button>
          <button class="btn btn-sm" data-export-fmt="csv">CSV List</button>
          <button class="btn btn-sm" data-export-fmt="json">JSON Backup</button>
          <button class="btn btn-sm" id="printBuildBtn">Print</button>
          <div class="spacer"></div>
          <button class="btn btn-sm btn-primary" id="jumpAutoBuildBtn">Optimize for Budget →</button>
        </div>
      </div>

      <div class="sidebar-stack">
        <div class="card">
          <div class="card-header">
            <div class="card-title">Compatibility &amp; Physics</div>
            <span class="pill ${compat.status === "error" ? "pill-err" : compat.status === "warning" ? "pill-warn" : "pill-ok"}">
              Score ${compat.score}/100
            </span>
          </div>
          <div class="issue-list">${issueItemsHtml}</div>
          <div style="margin-top:12px">
            ${renderCaseBlueprintSvg(compat, resolvedMap)}
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div class="card-title">Multi-Store Cart Optimizer</div>
            <span class="pill pill-info">${cart.split?.store_count || 0} store${cart.split?.store_count === 1 ? "" : "s"}</span>
          </div>

          <div class="grid-2" style="margin-bottom:10px">
            <div class="field">
              <label for="taxPctInput">Tax / Sales Tax %</label>
              <input class="input mono" id="taxPctInput" type="number" min="0" max="30" step="0.5" value="${state.taxPct}" />
            </div>
            <div class="field">
              <label for="comboPctInput">Combo Discount %</label>
              <input class="input mono" id="comboPctInput" type="number" min="0" max="25" step="0.5" value="${state.comboPct}" />
            </div>
          </div>

          <div style="margin-bottom:8px">${splitStoresHtml}</div>

          <div class="cart-total-box">
            <div>
              <div class="eyebrow">Best Split Total</div>
              <div class="muted" style="font-size:11px">
                Ship ${cart.split?.shipping ? formatMoney(cart.split.shipping) : "Free"}
                ${cart.split?.discount ? ` · -${formatMoney(cart.split.discount)} disc` : ""}
                ${cart.split?.tax ? ` · +${formatMoney(cart.split.tax)} tax` : ""}
              </div>
            </div>
            <div class="mono strong" style="font-size:20px;color:var(--ok)">${formatMoney(cart.split?.total || 0)}</div>
          </div>
          ${cart.savings_vs_best_single > 0 ? `<div style="font-size:11.5px;color:var(--ok);margin-top:6px">💰 Splitting saves <strong>${formatMoney(cart.savings_vs_best_single)}</strong> vs cheapest single store.</div>` : ""}

          ${singleStoreHtml ? `<div class="eyebrow" style="margin:12px 0 6px">Single-Store Alternatives</div>${singleStoreHtml}` : ""}
        </div>
      </div>
    </div>
  `;

  // Wire events
  panel.querySelectorAll("[data-pick-slot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const slot = btn.dataset.pickSlot;
      const extraIdx = btn.dataset.extraIdx !== "" ? Number(btn.dataset.extraIdx) : null;
      handlers.openSlotPicker(slot, extraIdx);
    });
  });

  panel.querySelectorAll("[data-remove-slot]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const slot = btn.dataset.removeSlot;
      const extraIdx = btn.dataset.extraIdx !== "" ? Number(btn.dataset.extraIdx) : null;
      handlers.removeSlot(slot, extraIdx);
    });
  });

  panel.querySelectorAll("[data-lock-slot]").forEach((btn) => {
    btn.addEventListener("click", () => handlers.toggleLock(btn.dataset.lockSlot));
  });

  panel.querySelectorAll("[data-store-slot]").forEach((sel) => {
    sel.addEventListener("change", () => {
      const slot = sel.dataset.storeSlot;
      const extraIdx = sel.dataset.extraIdx !== "" ? Number(sel.dataset.extraIdx) : null;
      handlers.changeSlotStore(slot, sel.value, extraIdx);
    });
  });

  panel.querySelectorAll("[data-inspect-part]").forEach((el) => {
    el.addEventListener("click", () => handlers.inspectPart(el.dataset.inspectPart));
  });

  panel.querySelector("#addExtraStorageBtn")?.addEventListener("click", () => {
    handlers.openSlotPicker("extra_storage", (state.parts.extra_storage || []).length);
  });

  panel.querySelector("#toggleExtrasBtn")?.addEventListener("click", () => {
    state.showExtras = !state.showExtras;
    renderBuilder(handlers);
  });

  panel.querySelector("#clearBuildBtn")?.addEventListener("click", () => {
    state.buildId = null;
    state.buildName = "New Custom Build";
    state.parts = {};
    state.checklist = {};
    handlers.refreshAnalysis();
    toast("Build cleared", "info");
  });

  panel.querySelector("#saveBuildBtn")?.addEventListener("click", () => handlers.saveCurrentBuild());
  panel.querySelector("#printBuildBtn")?.addEventListener("click", () => window.print());
  panel.querySelector("#jumpAutoBuildBtn")?.addEventListener("click", () => handlers.switchTab("autobuilder"));

  panel.querySelector("#taxPctInput")?.addEventListener("change", (e) => {
    state.taxPct = Math.max(0, Number(e.target.value || 0));
    handlers.refreshAnalysis();
  });
  panel.querySelector("#comboPctInput")?.addEventListener("change", (e) => {
    state.comboPct = Math.max(0, Number(e.target.value || 0));
    handlers.refreshAnalysis();
  });

  panel.querySelectorAll("[data-export-fmt]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const fmt = btn.dataset.exportFmt;
      try {
        const res = await api("/api/export", {
          method: "POST",
          body: {
            format: fmt,
            name: state.buildName,
            parts: state.parts,
            region: state.region,
            currency: state.currency,
            used_mode: state.usedMode,
            tax_pct: state.taxPct,
            combo_pct: state.comboPct,
          },
        });
        openModal(
          `Export Build (${fmt.toUpperCase()})`,
          `
            <textarea class="input" rows="16" id="exportOutput">${escapeHtml(res.content)}</textarea>
            <div class="row-wrap" style="justify-content:flex-end">
              <button class="btn btn-sm" id="downloadExportBtn">Download File</button>
              <button class="btn btn-primary btn-sm" id="copyExportBtn">Copy to Clipboard</button>
            </div>
          `
        );
        document.getElementById("copyExportBtn")?.addEventListener("click", () => {
          navigator.clipboard?.writeText(res.content);
          toast("Copied to clipboard!", "ok");
        });
        document.getElementById("downloadExportBtn")?.addEventListener("click", () => {
          const ext = fmt === "markdown" ? "md" : fmt;
          const blob = new Blob([res.content], { type: "text/plain;charset=utf-8" });
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = `rigforge-build.${ext}`;
          a.click();
        });
      } catch (err) {
        toast(`Export failed: ${err.message}`, "err");
      }
    });
  });

  panel.querySelector("#importUrlQuickBtn")?.addEventListener("click", () => {
    openImportUrlModal(handlers);
  });
}

export function openImportUrlModal(handlers) {
  openModal(
    "Import Part from Any Store URL",
    `
      <p class="muted" style="font-size:12.5px">
        Paste a product page URL (EliteHubs, PrimeABGB, MDComputers, Vedant, Vishal, Newegg, Amazon, etc.). We extract title, live price, stock &amp; specs automatically using JSON-LD / OpenGraph.
      </p>
      <div class="field">
        <label>Product URL</label>
        <input class="input" id="impUrlInput" placeholder="https://elitehubs.com/products/..." />
      </div>
      <div class="grid-2">
        <div class="field">
          <label>Category Hint (optional)</label>
          <select class="select" id="impCatSelect">
            <option value="">Auto-detect</option>
            ${SLOT_ORDER.map((s) => `<option value="${s.key}">${s.label}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>Add to Active Build?</label>
          <select class="select" id="impAddBuild">
            <option value="yes">Yes — save &amp; add to build</option>
            <option value="no">No — save to catalog only</option>
          </select>
        </div>
      </div>
      <div id="impResultBox"></div>
      <div class="row-wrap" style="justify-content:flex-end">
        <button class="btn btn-sm" id="impCancelBtn">Cancel</button>
        <button class="btn btn-primary btn-sm" id="impSubmitBtn">Fetch &amp; Import</button>
      </div>
    `
  );
  document.getElementById("impCancelBtn")?.addEventListener("click", closeModal);
  document.getElementById("impSubmitBtn")?.addEventListener("click", async () => {
    const url = document.getElementById("impUrlInput").value.trim();
    const cat = document.getElementById("impCatSelect").value;
    const addToBuild = document.getElementById("impAddBuild").value === "yes";
    const btn = document.getElementById("impSubmitBtn");
    const out = document.getElementById("impResultBox");
    if (!url) return toast("Enter a valid product URL", "warn");
    btn.disabled = true;
    btn.textContent = "Fetching…";
    try {
      const res = await api("/api/import-url", {
        method: "POST",
        body: { url, region: state.region, category_hint: cat, save: true },
      });
      if (addToBuild && res.part_id && res.part?.category && res.part.category !== "laptop") {
        const slot = res.part.category;
        const hadPrev = Object.prototype.hasOwnProperty.call(state.parts, slot);
        const prevPart = hadPrev ? structuredClone(state.parts[slot]) : undefined;
        state.parts[slot] = { part_id: res.part_id, store_id: res.offer.store_id };
        const ok = await handlers.refreshAnalysis();
        if (!ok) {
          if (hadPrev) state.parts[slot] = prevPart;
          else delete state.parts[slot];
          out.innerHTML = `<div class="issue-item error"><div class="issue-title">Imported to catalog, but build analysis failed</div><div class="issue-detail">Previous ${escapeHtml(slot.toUpperCase())} was kept intact.</div></div>`;
          return;
        }
      }
      const laptopNote = res.part?.category === "laptop" ? " · Saved to Laptops catalog" : "";
      out.innerHTML = `<div class="issue-item" style="border-left-color:var(--ok);background:var(--ok-dim)">
        <div class="issue-title">Imported: ${escapeHtml(res.part.name)}</div>
        <div class="issue-detail">${escapeHtml(res.part.category.toUpperCase())} · ${formatMoney(res.offer.price_native, res.offer.currency)} (${escapeHtml(res.offer.store_name)})${laptopNote}</div>
      </div>`;
      toast(res.part?.category === "laptop" ? "Laptop imported to Laptops section!" : "Part imported from URL!", "ok");
    } catch (err) {
      out.innerHTML = `<div class="issue-item error"><div class="issue-title">Import failed</div><div class="issue-detail">${escapeHtml(err.message)}</div></div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = "Fetch & Import";
    }
  });
}
