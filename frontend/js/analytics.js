// Performance, Bottleneck, 10-Game FPS, Local AI/LLM VRAM & Smart Monitor Matcher

import { escapeHtml, formatMoney, state, toast } from "./api.js";

function renderBottleneckGauge(bn) {
  const pct = Number(bn?.percent || 0);
  const side = bn?.side || "incomplete";
  const angle =
    side === "cpu"
      ? Math.max(-75, -pct * 1.4)
      : side === "gpu"
        ? Math.min(75, pct * 1.4)
        : 0;
  const color = side === "balanced" ? "#10b981" : side === "cpu" ? "#ef4444" : side === "gpu" ? "#38bdf8" : "#64748b";

  return `
    <div style="text-align:center">
      <svg viewBox="0 0 240 132" width="100%" style="max-width:270px">
        <path d="M 24 114 A 96 96 0 0 1 216 114" fill="none" stroke="rgba(148,163,184,0.18)" stroke-width="16" stroke-linecap="round"/>
        <path d="M 76 30 A 96 96 0 0 1 164 30" fill="none" stroke="#10b981" stroke-width="16" opacity="0.45"/>
        <g transform="rotate(${angle} 120 114)">
          <line x1="120" y1="114" x2="120" y2="30" stroke="${color}" stroke-width="3.5" stroke-linecap="round"/>
        </g>
        <circle cx="120" cy="114" r="8" fill="${color}"/>
        <text x="28" y="128" fill="#ef4444" font-size="9" font-family="monospace">CPU BOUND</text>
        <text x="120" y="100" fill="${color}" font-size="16" font-weight="800" font-family="monospace" text-anchor="middle">${side === "incomplete" ? "—" : `${pct}%`}</text>
        <text x="212" y="128" fill="#38bdf8" font-size="9" font-family="monospace" text-anchor="end">GPU BOUND</text>
      </svg>
      <div class="muted" style="font-size:12px;margin-top:4px">${escapeHtml(bn?.message || "")}</div>
    </div>
  `;
}

export function renderAnalytics(handlers) {
  const panel = document.getElementById("panel-analytics");
  const a = state.analysis;
  const perf = a?.performance || {};
  const compat = a?.compatibility || {};
  const therm = compat.thermals_acoustics || {};
  const aes = compat.aesthetics || {};
  const work = perf.workloads || {};
  const games = perf.games || [];
  const llm = perf.llm_matrix || [];
  const match = a?.monitor_matches || {};

  const maxFps = Math.max(120, ...games.map((g) => g.fps || 0));

  const gamesHtml = games.length
    ? games
        .map((g) => {
          const w = Math.min(100, Math.round((g.fps / maxFps) * 100));
          const cls = g.fps >= 120 ? "high" : g.fps < 55 ? "low" : "";
          return `
            <div class="fps-row">
              <div>
                <div style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${escapeHtml(g.game)}</div>
                <div class="muted" style="font-size:10.5px">${escapeHtml(g.note)} · 1% low ${g.low_1pct}</div>
              </div>
              <div class="fps-bar-track">
                <div class="fps-bar-fill ${cls}" style="width:${w}%"></div>
              </div>
              <div class="mono strong" style="text-align:right">${g.fps} FPS</div>
            </div>`;
        })
        .join("")
    : `<div class="muted" style="padding:18px;text-align:center">Add both a CPU and GPU in the PC Builder to simulate game FPS.</div>`;

  const llmRows = llm
    .map(
      (m) => `
      <tr>
        <td><strong>${escapeHtml(m.model)}</strong></td>
        <td class="mono">${m.vram_gb} GB</td>
        <td><span class="pill pill-sm ${m.status === "ok" ? "pill-ok" : m.status === "warning" ? "pill-warn" : "pill-err"}">${escapeHtml(m.fit)}</span></td>
        <td class="mono strong" style="text-align:right">${m.tok_s} tok/s</td>
      </tr>`
    )
    .join("");

  const monitorsHtml = (match.monitors || []).length
    ? (match.monitors || [])
        .map(
          (m) => `
      <div class="store-card">
        <div class="row-wrap" style="justify-content:space-between">
          <span class="pill pill-info">${escapeHtml(m.specs?.resolution || "1440p")} · ${m.specs?.refresh_hz || 144}Hz</span>
          <span class="mono strong">${formatMoney(m.best_price)}</span>
        </div>
        <div style="font-weight:700;font-size:13px">${escapeHtml(m.name)}</div>
        <div class="muted" style="font-size:11.5px">${m.specs?.size_inches || 27}" ${escapeHtml(m.specs?.panel || "IPS")} · ${escapeHtml(m.specs?.adaptive_sync || "Adaptive Sync")}</div>
        <button class="btn btn-sm btn-primary" data-add-match-cat="monitor" data-add-match-id="${escapeHtml(m.id)}" data-add-match-store="${escapeHtml(m.best_store_id || "")}" style="margin-top:auto">Add Monitor</button>
      </div>`
        )
        .join("")
    : `<div class="muted" style="grid-column:1/-1;padding:12px 0;font-size:12.5px">No live-synced monitors available yet. Sync regional stores to match displays.</div>`;

  const periphHtml = ["keyboard", "mouse", "headset"]
    .filter((k) => match[k])
    .map((k) => {
      const p = match[k];
      return `
        <div class="store-card">
          <div class="row-wrap" style="justify-content:space-between">
            <span class="eyebrow">${k.toUpperCase()}</span>
            <span class="mono strong">${formatMoney(p.best_price)}</span>
          </div>
          <div style="font-weight:600;font-size:12.5px">${escapeHtml(p.name)}</div>
          <button class="btn btn-xs" data-add-match-cat="${k}" data-add-match-id="${escapeHtml(p.id)}" data-add-match-store="${escapeHtml(p.best_store_id || "")}" style="margin-top:auto">+ Add to Build</button>
        </div>`;
    })
    .join("");

  panel.innerHTML = `
    <div class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div>
          <div class="card-title">Performance, Bottleneck &amp; Local AI Lab</div>
          <div class="muted" style="font-size:12px">Estimated real-world raster/RT gaming FPS, workstation scores, and LLM VRAM throughput</div>
        </div>
        <div class="row-wrap">
          <div class="row-wrap" style="gap:4px">
            ${["1080p", "1440p", "4K"]
              .map((r) => `<button class="btn btn-sm ${state.resolution === r ? "btn-primary" : ""}" data-res-btn="${r}">${r}</button>`)
              .join("")}
          </div>
          <select class="compact-select" id="upscalingSelect">
            <option value="off" ${state.upscaling === "off" ? "selected" : ""}>Upscaling: Off (Native)</option>
            <option value="quality" ${state.upscaling === "quality" ? "selected" : ""}>DLSS / FSR Quality</option>
            <option value="balanced" ${state.upscaling === "balanced" ? "selected" : ""}>DLSS / FSR Balanced</option>
          </select>
          <label class="toggle-chip"><input type="checkbox" id="fgToggle" ${state.frameGen ? "checked" : ""} /> Frame Gen</label>
        </div>
      </div>

      <div class="grid-4">
        <div class="metric-box">
          <div class="metric-label">Avg FPS (${state.resolution})</div>
          <div class="metric-value" style="color:var(--accent)">${perf.avg_fps?.active ? Math.round(perf.avg_fps.active) : 0}</div>
          <div class="metric-sub">1080p: ${Math.round(perf.avg_fps?.["1080p"] || 0)} · 4K: ${Math.round(perf.avg_fps?.["4K"] || 0)}</div>
        </div>
        <div class="metric-box">
          <div class="metric-label">Cost per FPS (${state.resolution})</div>
          <div class="metric-value" style="color:var(--ok)">${perf.cost_per_fps ? formatMoney(perf.cost_per_fps) : "—"}</div>
          <div class="metric-sub">Lower is better value</div>
        </div>
        <div class="metric-box">
          <div class="metric-label">Thermals &amp; Acoustics</div>
          <div class="metric-value">${therm.estimated_cpu_temp_c || "—"}°C / ${therm.estimated_noise_dba || "—"} <span style="font-size:12px">dBA</span></div>
          <div class="metric-sub">GPU ~${therm.estimated_gpu_temp_c || "—"}°C · ${therm.heat_output_btu || 0} BTU/hr</div>
        </div>
        <div class="metric-box">
          <div class="metric-label">Aesthetic Cohesion</div>
          <div class="metric-value" style="color:var(--violet)">${aes.cohesion_score ?? 100}%</div>
          <div class="metric-sub">${escapeHtml(aes.dominant_theme || "—")} · ${aes.rgb_count || 0} RGB parts</div>
        </div>
      </div>
    </div>

    <div class="builder-grid" style="grid-template-columns:1.45fr 1fr;margin-bottom:16px">
      <div class="card">
        <div class="card-header">
          <div class="card-title">Estimated Game FPS (${escapeHtml(state.resolution)}${state.upscaling !== "off" ? ` · ${state.upscaling.toUpperCase()}` : ""}${state.frameGen ? " · FG" : ""})</div>
          <span class="pill pill-info">${escapeHtml(perf.tier_rating || "—")}</span>
        </div>
        <div class="fps-list">${gamesHtml}</div>
      </div>

      <div style="display:flex;flex-direction:column;gap:16px">
        <div class="card">
          <div class="card-header">
            <div class="card-title">CPU / GPU Balance</div>
            <span class="pill ${perf.bottleneck?.side === "balanced" ? "pill-ok" : "pill-info"}">${escapeHtml((perf.bottleneck?.side || "—").toUpperCase())}</span>
          </div>
          ${renderBottleneckGauge(perf.bottleneck)}
        </div>

        <div class="card">
          <div class="card-header"><div class="card-title">Creator &amp; Productivity</div></div>
          <div class="grid-2" style="gap:8px">
            <div class="mini-stat"><div class="mini-stat-label">Cinebench Single</div><div class="mini-stat-val">${(work.cinebench_single || 0).toLocaleString()}</div></div>
            <div class="mini-stat"><div class="mini-stat-label">Cinebench Multi</div><div class="mini-stat-val">${(work.cinebench_multi || 0).toLocaleString()}</div></div>
            <div class="mini-stat"><div class="mini-stat-label">Blender GPU</div><div class="mini-stat-val">${(work.blender_gpu || 0).toLocaleString()}</div></div>
            <div class="mini-stat"><div class="mini-stat-label">4K Video Score</div><div class="mini-stat-val">${(work.video_4k_score || 0).toLocaleString()}</div></div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px">
      <div class="card-header">
        <div>
          <div class="card-title">Local AI / LLM Inference Estimator (Quantized Q4)</div>
          <div class="muted" style="font-size:12px">Approximate VRAM fit &amp; tokens/sec based on GPU memory capacity and bandwidth</div>
        </div>
        <span class="pill pill-accent">AI Score: ${work.ai_score || 0}</span>
      </div>
      <div class="data-table-wrap">
        <table class="data-table">
          <thead><tr><th>Model (Q4_K_M)</th><th>Est. VRAM</th><th>Memory Fit</th><th style="text-align:right">Est. Speed</th></tr></thead>
          <tbody>${llmRows}</tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-header">
        <div>
          <div class="card-title">Smart Monitor &amp; Peripheral Matcher</div>
          <div class="muted" style="font-size:12px">${escapeHtml(match.reason || "")}</div>
        </div>
        <span class="pill pill-ok">Target: ${escapeHtml(match.target_resolution || "1440p")}</span>
      </div>
      <div class="grid-3" style="margin-bottom:12px">${monitorsHtml}</div>
      ${periphHtml ? `<div class="eyebrow" style="margin-bottom:6px">Theme-Matched Peripherals</div><div class="grid-3">${periphHtml}</div>` : ""}
    </div>
  `;

  panel.querySelectorAll("[data-res-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.resolution = btn.dataset.resBtn;
      handlers.refreshAnalysis();
    });
  });
  panel.querySelector("#upscalingSelect")?.addEventListener("change", (e) => {
    state.upscaling = e.target.value;
    handlers.refreshAnalysis();
  });
  panel.querySelector("#fgToggle")?.addEventListener("change", (e) => {
    state.frameGen = e.target.checked;
    handlers.refreshAnalysis();
  });
  panel.querySelectorAll("[data-add-match-id]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ok = await handlers.assignPartToBuild(btn.dataset.addMatchCat, btn.dataset.addMatchId, btn.dataset.addMatchStore);
      if (ok) {
        toast(`Added ${btn.dataset.addMatchCat} to build!`, "ok");
      }
    });
  });
}
