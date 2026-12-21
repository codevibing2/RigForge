// Shared API client, hybrid local/static mode detector, currency formatter, and reactive state

import { ensureStaticSnapshotLoaded, handleStaticApi } from "./static_engine.js";

export const LOCAL_ENGINE_URL = "http://127.0.0.1:8765";
export const REGION_CURRENCY = { IN: "INR", US: "USD", UK: "GBP", EU: "EUR" };
export const CURRENCY_SYMBOL = { INR: "₹", USD: "$", GBP: "£", EUR: "€" };

export const SLOT_ORDER = [
  { key: "cpu", label: "CPU", group: "core", hint: "Processor" },
  { key: "gpu", label: "Graphics Card", group: "core", hint: "GPU" },
  { key: "motherboard", label: "Motherboard", group: "core", hint: "Socket & Chipset" },
  { key: "ram", label: "Memory (RAM)", group: "core", hint: "DDR4 / DDR5 Kit" },
  { key: "storage", label: "Primary Storage", group: "core", hint: "OS NVMe / SSD" },
  { key: "psu", label: "Power Supply", group: "core", hint: "ATX / SFX PSU" },
  { key: "case", label: "PC Case", group: "core", hint: "Cabinet / Chassis" },
  { key: "cooler", label: "CPU Cooler", group: "core", hint: "Air / AIO Liquid" },
  { key: "monitor", label: "Monitor", group: "extras", hint: "Display" },
  { key: "keyboard", label: "Keyboard", group: "extras", hint: "Mechanical / HE" },
  { key: "mouse", label: "Mouse", group: "extras", hint: "Gaming Mouse" },
  { key: "headset", label: "Headset", group: "extras", hint: "Audio" },
];

export const CATEGORY_LABELS = {
  all: "All Parts",
  cpu: "CPUs",
  gpu: "GPUs",
  motherboard: "Motherboards",
  ram: "RAM",
  storage: "Storage",
  psu: "PSUs",
  case: "Cases",
  cooler: "Coolers",
  monitor: "Monitors",
  keyboard: "Keyboards",
  mouse: "Mice",
  headset: "Headsets",
  laptop: "Laptops",
};

export const state = {
  activeTab: "builder",
  region: "IN",
  currency: "INR",
  usedMode: false,
  theme: "dark",
  taxPct: 0,
  comboPct: 0,
  resolution: "1440p",
  upscaling: "off",
  frameGen: false,

  buildId: null,
  buildName: "Custom PC Build",
  budgetNative: 150000,
  useCase: "1440p_gaming",
  parts: {}, // { cpu: {part_id, store_id?, locked?}, extra_storage: [...] }
  checklist: {},

  bootstrap: null,
  presets: null,
  analysis: null,
  catalogPickerSlot: null, // when picking/swapping a part from Builder
  catalogCategory: "gpu",
  autoResults: null,
  compareIds: [],
  showExtras: false,
  backendMode: "local", // "local" | "hybrid" | "static"
  localBackendUrl: LOCAL_ENGINE_URL,
};

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function safeUrl(url) {
  if (!url) return "";
  const s = String(url).trim();
  return s.startsWith("http://") || s.startsWith("https://") ? s : "";
}

export function formatSyncTime(iso) {
  if (!iso) return "Never";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return String(iso);
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatMoney(amount, currency = state.currency) {
  const sym = CURRENCY_SYMBOL[currency] || "$";
  const num = Number(amount || 0);
  if (!Number.isFinite(num)) return `${sym}0`;
  if (currency === "INR") {
    const neg = num < 0;
    const rounded = Math.round(Math.abs(num));
    const s = String(rounded);
    let formatted = s;
    if (s.length > 3) {
      const last3 = s.slice(-3);
      let rest = s.slice(0, -3);
      const groups = [];
      while (rest.length > 2) {
        groups.unshift(rest.slice(-2));
        rest = rest.slice(0, -2);
      }
      if (rest) groups.unshift(rest);
      formatted = `${groups.join(",")},${last3}`;
    }
    return `${neg ? "-" : ""}${sym}${formatted}`;
  }
  const neg = num < 0;
  return `${neg ? "-" : ""}${sym}${Math.abs(num).toLocaleString("en-US", {
    minimumFractionDigits: Math.abs(num) % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  })}`;
}

export function formatShortBudget(amount, currency = state.currency) {
  const sym = CURRENCY_SYMBOL[currency] || "$";
  if (currency === "INR") {
    if (amount >= 100000) return `${sym}${(amount / 100000).toFixed(amount % 100000 === 0 ? 0 : 2)}L`;
    return `${sym}${Math.round(amount / 1000)}K`;
  }
  return `${sym}${amount.toLocaleString("en-US")}`;
}

export function colorHex(colorName) {
  const c = String(colorName || "black").toLowerCase();
  if (c === "white") return "#f1f5f9";
  if (c === "silver") return "#cbd5e1";
  if (c === "grey" || c === "gray") return "#64748b";
  if (c === "wood") return "#b07d52";
  if (c === "pink") return "#f472b6";
  return "#1e293b";
}

export function partSpecChips(part) {
  if (!part || !part.specs) return [];
  const s = part.specs;
  const cat = part.category;
  const chips = [];
  if (cat === "cpu") {
    if (s.socket) chips.push(s.socket);
    if (s.cores) chips.push(`${s.cores}C/${s.threads || s.cores * 2}T`);
    if (s.boost_ghz) chips.push(`${s.boost_ghz} GHz`);
    if (part.tdp_watts) chips.push(`${part.tdp_watts}W TDP`);
  } else if (cat === "gpu") {
    if (s.vram_gb) chips.push(`${s.vram_gb}GB VRAM`);
    if (s.length_mm) chips.push(`${s.length_mm}mm`);
    if (part.tdp_watts) chips.push(`${part.tdp_watts}W`);
    if (s.power_connector) chips.push(s.power_connector);
  } else if (cat === "motherboard") {
    if (s.socket) chips.push(s.socket);
    if (s.chipset) chips.push(s.chipset);
    if (s.ddr_type) chips.push(s.ddr_type);
    if (s.form_factor) chips.push(s.form_factor);
    if (s.wifi && s.wifi !== "No") chips.push(s.wifi);
  } else if (cat === "ram") {
    if (s.capacity_gb) chips.push(`${s.capacity_gb}GB (${s.sticks || 2}x)`);
    if (s.ddr_type && s.speed_mts) chips.push(`${s.ddr_type}-${s.speed_mts}`);
    if (s.cl) chips.push(`CL${s.cl}`);
    if (s.height_mm) chips.push(`${s.height_mm}mm`);
  } else if (cat === "storage") {
    if (s.capacity_gb) chips.push(s.capacity_gb >= 1000 ? `${s.capacity_gb / 1000}TB` : `${s.capacity_gb}GB`);
    if (s.interface) chips.push(s.interface);
    if (s.read_mb_s) chips.push(`${s.read_mb_s} MB/s`);
    if (s.dram_cache) chips.push("DRAM");
  } else if (cat === "psu") {
    if (s.wattage) chips.push(`${s.wattage}W`);
    if (s.efficiency) chips.push(s.efficiency.replace("80+ ", ""));
    if (s.atx_version) chips.push(`ATX ${s.atx_version}`);
    if (s.form_factor) chips.push(s.form_factor);
    if (s.tier) chips.push(`Tier ${s.tier}`);
  } else if (cat === "case") {
    if (Array.isArray(s.form_factors)) chips.push(s.form_factors[0]);
    if (s.max_gpu_mm) chips.push(`GPU≤${s.max_gpu_mm}mm`);
    if (s.max_cooler_mm) chips.push(`Air≤${s.max_cooler_mm}mm`);
    if (s.airflow_score) chips.push(`Flow ${s.airflow_score}/10`);
  } else if (cat === "cooler") {
    if (s.type === "AIO") chips.push(`${s.rad_size_mm}mm AIO`);
    else chips.push(`Air ${s.height_mm}mm`);
    if (s.tdp_capacity_w) chips.push(`${s.tdp_capacity_w}W cap`);
    if (s.noise_dba) chips.push(`${s.noise_dba} dBA`);
  } else if (cat === "monitor") {
    if (s.size_inches) chips.push(`${s.size_inches}"`);
    if (s.resolution) chips.push(s.resolution);
    if (s.refresh_hz) chips.push(`${s.refresh_hz}Hz`);
    if (s.panel) chips.push(s.panel);
  } else if (cat === "keyboard") {
    if (s.layout) chips.push(s.layout);
    if (s.switches) chips.push(s.switches);
    if (s.wireless) chips.push("Wireless");
  } else if (cat === "mouse") {
    if (s.weight_g) chips.push(`${s.weight_g}g`);
    if (s.dpi) chips.push(`${s.dpi} DPI`);
    if (s.wireless) chips.push("Wireless");
  } else if (cat === "headset") {
    if (s.driver_mm) chips.push(`${s.driver_mm}mm`);
    if (s.wireless) chips.push("Wireless");
    if (s.surround) chips.push(s.surround);
  } else if (cat === "laptop") {
    if (s.cpu && s.cpu !== "Unknown CPU") chips.push(s.cpu);
    if (s.gpu) chips.push(s.vram_gb ? `${s.gpu.replace(" Laptop", "")} ${s.vram_gb}GB` : s.gpu.replace(" Laptop", ""));
    if (s.ram_gb) chips.push(`${s.ram_gb}GB${s.ram_type ? ` ${s.ram_type}` : " RAM"}`);
    if (s.storage_gb) chips.push(s.storage_gb >= 1000 ? `${s.storage_gb / 1000}TB SSD` : `${s.storage_gb}GB SSD`);
    if (s.screen_size) chips.push(`${s.screen_size}"${s.refresh_rate ? ` ${s.refresh_rate}Hz` : ""}`);
    if (s.panel && (s.panel === "OLED" || s.panel === "Mini-LED")) chips.push(s.panel);
  }
  return chips;
}

export function isLocalHostOrigin() {
  if (typeof window === "undefined" || !window.location) return true;
  const { protocol, hostname } = window.location;
  if (protocol === "file:") return false;
  const h = String(hostname || "").toLowerCase();
  return h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]";
}

export function getReleasesUrl() {
  if (typeof window !== "undefined" && window.location) {
    const { hostname, pathname } = window.location;
    const m = String(hostname || "").match(/^([^.]+)\.github\.io$/i);
    if (m) {
      const seg = String(pathname || "").split("/").filter(Boolean)[0] || "RigForge";
      return `https://github.com/${m[1]}/${seg}/releases/latest`;
    }
  }
  return "https://github.com/codevibing2/RigForge/releases/latest";
}

let modeInitPromise = null;

export async function probeLocalEngine(timeoutMs = 1200) {
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const resp = await fetch(`${LOCAL_ENGINE_URL}/api/health`, {
      method: "GET",
      mode: "cors",
      cache: "no-store",
      headers: { Accept: "application/json" },
      ...(controller ? { signal: controller.signal } : {}),
    });
    if (!resp.ok) return false;
    const data = await resp.json().catch(() => ({}));
    return Boolean(data && (data.status === "ok" || data.service === "rigforge"));
  } catch {
    return false;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export async function detectBackendMode(force = false) {
  if (!force && modeInitPromise) return modeInitPromise;
  modeInitPromise = (async () => {
    if (isLocalHostOrigin()) {
      state.backendMode = "local";
      return "local";
    }
    const localUp = await probeLocalEngine(1200);
    if (localUp) {
      state.backendMode = "hybrid";
      state.localBackendUrl = LOCAL_ENGINE_URL;
      return "hybrid";
    }
    state.backendMode = "static";
    await ensureStaticSnapshotLoaded();
    return "static";
  })();
  return modeInitPromise;
}

export function resolveApiUrl(path) {
  const raw = String(path || "");
  if (/^https?:\/\//i.test(raw)) return raw;
  const normalized = raw.startsWith("/") ? raw : `/${raw}`;
  if (typeof window === "undefined" || !window.location) return normalized;

  if (state.backendMode === "hybrid") {
    return `${state.localBackendUrl.replace(/\/$/, "")}${normalized}`;
  }

  const { protocol, hostname, port } = window.location;
  if (protocol === "file:") {
    return `${LOCAL_ENGINE_URL}${normalized}`;
  }
  const hostLower = String(hostname || "").toLowerCase();
  if (hostLower === "localhost" || hostLower === "::1" || hostLower === "[::1]") {
    const targetPort = port || "8765";
    return `${protocol}//127.0.0.1:${targetPort}${normalized}`;
  }
  return normalized;
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export async function api(path, options = {}) {
  await detectBackendMode(false);

  const { retries, ...fetchOptions } = options;
  const method = String(fetchOptions.method || "GET").toUpperCase();
  const rawBody = fetchOptions.body;
  const parsedBody =
    rawBody === undefined || rawBody === null
      ? null
      : typeof rawBody === "string"
        ? (() => {
            try {
              return JSON.parse(rawBody);
            } catch {
              return {};
            }
          })()
        : rawBody;

  if (state.backendMode === "static") {
    return handleStaticApi(path, method, parsedBody);
  }

  const headers = { Accept: "application/json", ...(fetchOptions.headers || {}) };
  let body = rawBody;
  if (body !== undefined && body !== null) {
    if (typeof body !== "string") {
      body = JSON.stringify(body);
    }
    if (!headers["Content-Type"] && !headers["content-type"]) {
      headers["Content-Type"] = "application/json";
    }
  } else {
    delete headers["Content-Type"];
    delete headers["content-type"];
  }

  const opts = {
    cache: "no-store",
    ...fetchOptions,
    method,
    headers,
    ...(body !== undefined ? { body } : {}),
  };

  const url = resolveApiUrl(path);
  const isReadOrSafePost =
    method === "GET" ||
    method === "HEAD" ||
    path.startsWith("/api/analyze") ||
    path.startsWith("/api/autobuild") ||
    path.startsWith("/api/compare");
  const maxRetries = typeof retries === "number" ? Math.max(0, retries) : isReadOrSafePost ? 2 : 0;

  let lastErr = null;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      const resp = await fetch(url, opts);
      const text = await resp.text();
      let data = {};
      let parseFailed = false;
      try {
        data = text ? JSON.parse(text) : {};
      } catch {
        parseFailed = Boolean(text);
        data = { raw: text };
      }

      if (!resp.ok) {
        if ((resp.status === 502 || resp.status === 503 || resp.status === 504) && attempt < maxRetries) {
          await delay(250 * (attempt + 1));
          continue;
        }
        const serverMsg =
          data && typeof data.error === "string" && data.error.trim()
            ? data.error.trim()
            : parseFailed
              ? text.replace(/\s+/g, " ").trim().slice(0, 140)
              : resp.statusText || "Request failed";
        const err = new Error(
          serverMsg.startsWith(`HTTP ${resp.status}`) ? serverMsg : `HTTP ${resp.status}: ${serverMsg}`
        );
        err.status = resp.status;
        err.data = data;
        err.url = url;
        throw err;
      }

      if (parseFailed) {
        const err = new Error(`Invalid JSON response from ${path} (HTTP ${resp.status})`);
        err.status = resp.status;
        err.data = data;
        err.url = url;
        throw err;
      }
      return data;
    } catch (err) {
      if (err && typeof err.status === "number") {
        throw err;
      }
      lastErr = err;
      if (attempt < maxRetries) {
        await delay(250 * (attempt + 1));
        continue;
      }
    }
  }

  // If hybrid connection to local RigForge.exe dropped mid-session, fall back gracefully to static snapshot
  if (state.backendMode === "hybrid") {
    try {
      await ensureStaticSnapshotLoaded();
      state.backendMode = "static";
      return await handleStaticApi(path, method, parsedBody);
    } catch {
      // Fall through to standard network error
    }
  }

  const netErr = new Error(
    `Cannot reach RigForge backend (${url}) — the local server may still be starting or stopped.`
  );
  netErr.isNetworkError = true;
  netErr.url = url;
  netErr.cause = lastErr;
  throw netErr;
}

export function toast(msg, type = "info") {
  const stack = document.getElementById("toastStack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s";
    setTimeout(() => el.remove(), 260);
  }, 3200);
}

export function openModal(title, htmlContent) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = htmlContent;
  document.getElementById("modalBackdrop").classList.remove("hidden");
}

export function closeModal() {
  document.getElementById("modalBackdrop").classList.add("hidden");
}

export function openDrawer(category, title, htmlContent) {
  document.getElementById("drawerCategory").textContent = category;
  document.getElementById("drawerTitle").textContent = title;
  document.getElementById("drawerBody").innerHTML = htmlContent;
  document.getElementById("drawerBackdrop").classList.remove("hidden");
  document.getElementById("partDrawer").classList.remove("hidden");
}

export function closeDrawer() {
  document.getElementById("drawerBackdrop").classList.add("hidden");
  document.getElementById("partDrawer").classList.add("hidden");
}
