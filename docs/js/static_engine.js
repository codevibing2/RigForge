// Client-side static snapshot engine for GitHub Pages / standalone web mode.
// Loads ./data/{bootstrap,parts,stores,presets}.json and runs builds (localStorage),
// compatibility, physics/clearances, 10-game FPS, bottleneck, LLM VRAM, cart optimizer,
// Auto-Builder, comparisons, and exports 100% locally in the browser.
import { analyzeCompatibility, analyzePerformance } from "./static_analysis.js";

const LS_BUILDS = "rigforge_builds_v1";
const LS_ALERTS = "rigforge_alerts_v1";
const LS_CUSTOM_PARTS = "rigforge_custom_parts_v1";
const LS_SETTINGS = "rigforge_settings_v1";
const LS_FX = "rigforge_fx_v1";

const REGION_CURRENCY = { IN: "INR", US: "USD", UK: "GBP", EU: "EUR" };
const CURRENCY_SYMBOL = { INR: "₹", USD: "$", GBP: "£", EUR: "€" };

const SLOT_LABELS = {
  cpu: "CPU",
  gpu: "Graphics Card",
  motherboard: "Motherboard",
  ram: "Memory (RAM)",
  storage: "Primary Storage",
  extra_storage: "Extra Storage",
  psu: "Power Supply",
  case: "PC Case",
  cooler: "CPU Cooler",
  monitor: "Monitor",
  keyboard: "Keyboard",
  mouse: "Mouse",
  headset: "Headset",
};

const CORE_DESKTOP_SLOTS = ["cpu", "gpu", "motherboard", "ram", "storage", "psu", "case", "cooler"];
const REQUIRED_PRESET_SLOTS = ["cpu", "gpu", "motherboard", "ram", "storage", "psu", "case"];

const USE_CASE_PROFILES = {
  "1080p_esports": {
    label: "1080p Esports & High FPS",
    splits: { gpu: 0.34, cpu: 0.23, motherboard: 0.12, ram: 0.08, storage: 0.07, psu: 0.07, case: 0.06, cooler: 0.03 },
    resolution: "1080p",
  },
  "1440p_gaming": {
    label: "1440p AAA Gaming",
    splits: { gpu: 0.41, cpu: 0.19, motherboard: 0.12, ram: 0.07, storage: 0.07, psu: 0.06, case: 0.05, cooler: 0.03 },
    resolution: "1440p",
  },
  "4k_gaming": {
    label: "4K Ultra & Ray Tracing",
    splits: { gpu: 0.46, cpu: 0.17, motherboard: 0.11, ram: 0.06, storage: 0.06, psu: 0.06, case: 0.05, cooler: 0.03 },
    resolution: "4K",
  },
  ai_llm: {
    label: "Local AI / LLM / CUDA",
    splits: { gpu: 0.48, cpu: 0.14, motherboard: 0.10, ram: 0.10, storage: 0.06, psu: 0.06, case: 0.04, cooler: 0.02 },
    resolution: "4K",
  },
  video_3d: {
    label: "Video Editing & 3D Render",
    splits: { gpu: 0.34, cpu: 0.25, motherboard: 0.11, ram: 0.10, storage: 0.08, psu: 0.05, case: 0.04, cooler: 0.03 },
    resolution: "1440p",
  },
  silent_workstation: {
    label: "Quiet Workstation",
    splits: { gpu: 0.26, cpu: 0.28, motherboard: 0.12, ram: 0.10, storage: 0.08, psu: 0.06, case: 0.05, cooler: 0.05 },
    resolution: "1440p",
  },
  sff_itx: {
    label: "Compact SFF / Mini-ITX",
    splits: { gpu: 0.36, cpu: 0.17, motherboard: 0.15, ram: 0.07, storage: 0.06, psu: 0.09, case: 0.07, cooler: 0.03 },
    resolution: "1440p",
  },
  budget_entry: {
    label: "Max-Value Starter PC",
    splits: { gpu: 0.37, cpu: 0.20, motherboard: 0.12, ram: 0.08, storage: 0.08, psu: 0.07, case: 0.06, cooler: 0.02 },
    resolution: "1080p",
  },
};

let snapshotPromise = null;
let snapshotData = null;

function readStorage(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeStorage(key, val) {
  try {
    window.localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // Ignore storage quota / private mode errors
  }
}

function slugifyId(prefix, text) {
  const clean = String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  const tail = Math.random().toString(36).slice(2, 7);
  return `${prefix ? `${prefix}-` : ""}${clean || "item"}-${tail}`;
}

function formatCurrency(amount, currency) {
  const sym = CURRENCY_SYMBOL[currency] || "$";
  const num = Number(amount || 0);
  if (currency === "INR") {
    const neg = num < 0;
    const s = String(Math.round(Math.abs(num)));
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
  return `${num < 0 ? "-" : ""}${sym}${Math.abs(num).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

async function fetchJsonRelative(relPath) {
  const resp = await fetch(relPath, { cache: "no-cache" });
  if (!resp.ok) {
    throw new Error(`Failed to load static snapshot ${relPath} (HTTP ${resp.status})`);
  }
  return resp.json();
}

export async function ensureStaticSnapshotLoaded() {
  if (snapshotData) return snapshotData;
  if (!snapshotPromise) {
    snapshotPromise = (async () => {
      const [bootstrap, partsFile, stores, presets] = await Promise.all([
        fetchJsonRelative("./data/bootstrap.json"),
        fetchJsonRelative("./data/parts.json"),
        fetchJsonRelative("./data/stores.json"),
        fetchJsonRelative("./data/presets.json"),
      ]);
      const parts = Array.isArray(partsFile?.items) ? partsFile.items : [];
      const partsById = new Map();
      for (const p of parts) {
        partsById.set(p.id, p);
      }
      const storesById = new Map();
      for (const s of stores?.stores || bootstrap?.stores || []) {
        storesById.set(s.id, s);
      }
      snapshotData = {
        bootstrap,
        parts,
        partsById,
        stores,
        storesById,
        presets,
        lastSynced: partsFile?.last_synced || bootstrap?.last_synced || null,
      };
      return snapshotData;
    })().catch((err) => {
      snapshotPromise = null;
      throw err;
    });
  }
  return snapshotPromise;
}

export function resetStaticSnapshotCache() {
  snapshotPromise = null;
  snapshotData = null;
}

function getAllParts(snap) {
  const custom = readStorage(LS_CUSTOM_PARTS, []);
  if (!custom.length) return snap.parts;
  return [...custom, ...snap.parts];
}

function getPartById(snap, pid) {
  const hit = snap.partsById.get(pid);
  if (hit) return hit;
  const custom = readStorage(LS_CUSTOM_PARTS, []);
  return custom.find((p) => p.id === pid) || null;
}

function getFxRatesMap(snap) {
  const map = { USD: 1.0, INR: 86.5, GBP: 0.79, EUR: 0.92 };
  for (const r of snap.bootstrap?.fx_rates || []) {
    if (r?.currency && Number(r.rate_per_usd) > 0) {
      map[r.currency] = Number(r.rate_per_usd);
    }
  }
  const savedFx = readStorage(LS_FX, null);
  if (savedFx && typeof savedFx === "object") {
    for (const [k, v] of Object.entries(savedFx)) {
      if (Number(v) > 0) map[k] = Number(v);
    }
  }
  return map;
}

function getFxRatesList(snap) {
  const map = getFxRatesMap(snap);
  const updated = snap.bootstrap?.fx_rates?.[0]?.updated_at || snap.lastSynced || new Date().toISOString();
  return ["EUR", "GBP", "INR", "USD"].map((currency) => ({
    currency,
    rate_per_usd: map[currency] || 1.0,
    updated_at: updated,
  }));
}

function convertPrice(snap, amount, fromCurr, toCurr) {
  const num = Number(amount || 0);
  if (!Number.isFinite(num)) return 0;
  if (fromCurr === toCurr) return num;
  const rates = getFxRatesMap(snap);
  const fromR = rates[fromCurr] || 1.0;
  const toR = rates[toCurr] || 1.0;
  return Math.round((num / fromR) * toR * 100) / 100;
}

function getOffersForRegion(part, region) {
  const offers = Array.isArray(part.offers) ? part.offers : [];
  const reg = String(region || "IN").toUpperCase();
  const inReg = offers.filter((o) => String(o.region || "").toUpperCase() === reg);
  return inReg.sort((a, b) => (Boolean(b.in_stock) - Boolean(a.in_stock)) || (a.price_native - b.price_native));
}

function getBestOffer(part, region) {
  const regOffers = getOffersForRegion(part, region);
  if (regOffers.length > 0) {
    return { offer: regOffers[0], isConverted: false, regionOffers: regOffers };
  }
  const all = [...(part.offers || [])].sort(
    (a, b) => (Boolean(b.in_stock) - Boolean(a.in_stock)) || ((a.price_usd || a.price_native) - (b.price_usd || b.price_native))
  );
  if (all.length > 0) {
    return { offer: all[0], isConverted: true, regionOffers: [] };
  }
  return { offer: null, isConverted: false, regionOffers: [] };
}

function enrichPartWithOffer(snap, part, region, currency, usedMode = false) {
  const targetCurr = currency || REGION_CURRENCY[region] || "INR";
  const { offer, isConverted, regionOffers } = getBestOffer(part, region);
  if (!offer) return null;

  const bestPriceNative = Number(offer.price_native || 0);
  const bestCurr = offer.currency || "INR";
  const bestPriceDisplay =
    targetCurr === "INR"
      ? Math.round(convertPrice(snap, bestPriceNative, bestCurr, targetCurr))
      : Math.round(convertPrice(snap, bestPriceNative, bestCurr, targetCurr) * 100) / 100;
  const anyInStock = regionOffers.length ? regionOffers.some((o) => o.in_stock) : Boolean(offer.in_stock);

  let displayPrice = bestPriceDisplay;
  if (usedMode) {
    const mult = Number(part.used_multiplier || 0.72);
    displayPrice = targetCurr === "INR" ? Math.round(bestPriceDisplay * mult) : Math.round(bestPriceDisplay * mult * 100) / 100;
  }

  const mrpNative = Number(offer.mrp_native || 0);
  let mrpDisplay = mrpNative > 0 ? convertPrice(snap, mrpNative, bestCurr, targetCurr) : 0;
  let discountPct = 0;
  let mrpEstimated = false;
  if (mrpNative > bestPriceNative && bestPriceNative > 0) {
    discountPct = Math.round(((mrpNative - bestPriceNative) / mrpNative) * 1000) / 10;
  } else if (bestPriceDisplay > 0) {
    const msrpUsd = Number(part.specs?.msrp_usd || part.msrp_usd || 0);
    if (msrpUsd > 0) {
      const regMult = region === "IN" ? 1.15 : region === "UK" || region === "EU" ? 1.12 : 1.0;
      let estMrp = convertPrice(snap, msrpUsd * regMult, "USD", targetCurr);
      if (targetCurr === "INR") estMrp = Math.round(estMrp);
      if (estMrp > bestPriceDisplay * 1.08) {
        discountPct = Math.min(45, Math.round(((estMrp - bestPriceDisplay) / estMrp) * 1000) / 10);
        mrpDisplay = estMrp;
        mrpEstimated = true;
      }
    }
  }

  let dealBadge = "";
  const hs = part.history_stats;
  if (hs && !isConverted && hs.min > 0 && bestPriceNative <= hs.min * 1.005 && hs.max > hs.min * 1.02) {
    dealBadge = "HISTORIC LOW";
  } else if (hs && !isConverted && hs.avg > 0 && bestPriceNative <= hs.avg * 0.94) {
    dealBadge = "HOT DEAL";
  } else if (discountPct >= 12) {
    dealBadge = `${Math.round(discountPct)}% OFF`;
  }

  let priceUsd = convertPrice(snap, bestPriceDisplay, targetCurr, "USD");
  if (usedMode) priceUsd *= Number(part.used_multiplier || 0.72);
  const perf = Number(part.perf_score || 0);
  const valueScore = perf > 0 ? Math.round((perf / Math.max(priceUsd, 15)) * 1000) / 100 : 0;
  const estFps1440 = part.category === "gpu" ? Math.round(Math.max(12, perf * 0.21) * 10) / 10 : 0;
  const costPerFps = estFps1440 > 0 ? Math.round((displayPrice / Math.max(estFps1440, 1)) * 10) / 10 : 0;

  return {
    ...part,
    best_price: displayPrice,
    new_price: bestPriceDisplay,
    currency: targetCurr,
    mrp_price: mrpDisplay,
    mrp_estimated: mrpEstimated,
    discount_pct: discountPct,
    deal_badge: dealBadge,
    in_stock: anyInStock,
    store_count: regionOffers.length,
    best_store_id: offer.store_id,
    best_store_name: isConverted ? `${offer.store_name} (FX est.)` : offer.store_name,
    best_url: offer.url || "",
    last_synced: offer.last_checked || snap.lastSynced,
    is_converted: isConverted,
    value_score: valueScore,
    cost_per_fps: costPerFps,
  };
}

function resolveBuildParts(snap, partsSpec, region, currency, usedMode = false) {
  const resolvedDict = {};
  const resolvedItems = [];
  let subtotal = 0;

  const buildItem = (slot, entry) => {
    const pid = typeof entry === "string" ? entry : String(entry?.part_id || "");
    if (!pid) return null;
    const storePref = typeof entry === "object" ? String(entry?.store_id || "") : "";
    const locked = typeof entry === "object" ? Boolean(entry?.locked) : false;
    const customPrice = typeof entry === "object" ? entry?.custom_price : null;
    const part = getPartById(snap, pid);

    if (!part) {
      return {
        slot,
        part: {
          id: pid,
          category: slot === "extra_storage" ? "storage" : slot,
          name: pid.replace(/[-_]+/g, " "),
          brand: "Unavailable",
          specs: {},
          perf_score: 0,
          work_score: 0,
          tdp_watts: 0,
          color: "black",
          has_rgb: false,
          missing_from_catalog: true,
        },
        locked,
        selected_store_id: "",
        selected_store_name: "No live listing",
        new_price: 0,
        effective_price: 0,
        currency,
        in_stock: false,
        no_live_listing: true,
        missing_from_catalog: true,
        url: "",
        last_synced: null,
        store_urls: [],
        shipping_display: 0,
        offers: [],
        is_converted: false,
      };
    }

    const { offer: fallbackOffer, isConverted: fbConverted, regionOffers } = getBestOffer(part, region);
    let chosen = storePref ? regionOffers.find((o) => o.store_id === storePref) : null;
    let isConverted = false;
    if (!chosen && regionOffers.length) {
      chosen = regionOffers.find((o) => o.in_stock) || regionOffers[0];
    } else if (!chosen && fallbackOffer) {
      chosen = fallbackOffer;
      isConverted = fbConverted;
    }

    let newPrice = 0;
    let effectivePrice = 0;
    let storeId = "";
    let storeName = "No live listing";
    let inStock = false;
    let noLive = false;
    let url = "";
    let shipDisp = 0;
    let lastSynced = null;

    if (customPrice !== null && customPrice !== undefined && Number(customPrice) >= 0) {
      newPrice = Number(customPrice);
      effectivePrice = newPrice;
      storeId = "custom";
      storeName = "Custom Price";
      inStock = true;
    } else if (chosen) {
      newPrice = convertPrice(snap, chosen.price_native, chosen.currency, currency);
      effectivePrice = usedMode ? newPrice * Number(part.used_multiplier || 0.72) : newPrice;
      effectivePrice = currency === "INR" ? Math.round(effectivePrice) : Math.round(effectivePrice * 100) / 100;
      storeId = chosen.store_id;
      storeName = chosen.store_name + (isConverted ? " (FX est.)" : "");
      inStock = Boolean(chosen.in_stock);
      url = chosen.url || "";
      shipDisp = convertPrice(snap, chosen.shipping_native || 0, chosen.currency, currency);
      lastSynced = chosen.last_checked || snap.lastSynced;
    } else {
      noLive = true;
    }

    const formattedOffers = regionOffers.map((o) => {
      let pDisp = convertPrice(snap, o.price_native, o.currency, currency);
      if (usedMode) pDisp *= Number(part.used_multiplier || 0.72);
      pDisp = currency === "INR" ? Math.round(pDisp) : Math.round(pDisp * 100) / 100;
      return {
        store_id: o.store_id,
        store_name: o.store_name,
        price: pDisp,
        currency,
        in_stock: Boolean(o.in_stock),
        url: o.url || "",
        last_synced: o.last_checked || snap.lastSynced,
      };
    });

    return {
      slot,
      part,
      locked,
      selected_store_id: storeId,
      selected_store_name: storeName,
      new_price: newPrice,
      effective_price: effectivePrice,
      currency,
      in_stock: inStock,
      no_live_listing: noLive,
      missing_from_catalog: false,
      url,
      last_synced: lastSynced,
      store_urls: formattedOffers.filter((o) => o.url),
      shipping_display: shipDisp,
      offers: formattedOffers,
      is_converted: isConverted,
    };
  };

  const ordered = ["cpu", "gpu", "motherboard", "ram", "storage", "psu", "case", "cooler", "monitor", "keyboard", "mouse", "headset"];
  for (const sl of ordered) {
    if (partsSpec?.[sl]) {
      const it = buildItem(sl, partsSpec[sl]);
      if (it) {
        if (!it.missing_from_catalog) resolvedDict[sl] = it.part;
        resolvedItems.push(it);
        subtotal += Number(it.effective_price || 0);
      }
    }
  }
  const extras = Array.isArray(partsSpec?.extra_storage) ? partsSpec.extra_storage : [];
  if (extras.length) {
    resolvedDict.extra_storage = [];
    extras.forEach((entry, idx) => {
      const it = buildItem("extra_storage", entry);
      if (it) {
        it.extra_index = idx;
        if (!it.missing_from_catalog) resolvedDict.extra_storage.push(it.part);
        resolvedItems.push(it);
        subtotal += Number(it.effective_price || 0);
      }
    });
  }

  return { resolvedDict, resolvedItems, subtotal: Math.round(subtotal * 100) / 100 };
}

function optimizeCart(snap, resolvedItems, region, currency, taxPct = 0, comboPct = 0, usedMode = false) {
  if (!resolvedItems.length) {
    return {
      currency,
      tax_pct: taxPct,
      combo_discount_pct: comboPct,
      split: { subtotal: 0, shipping: 0, discount: 0, tax: 0, total: 0, store_count: 0, stores: [] },
      single_stores: [],
      savings_vs_best_single: 0,
    };
  }

  let splitSubtotal = 0;
  const usedStores = new Map();
  const liveItems = resolvedItems.filter((it) => !it.no_live_listing && !it.missing_from_catalog);

  for (const it of liveItems) {
    const price = Number(it.effective_price || 0);
    splitSubtotal += price;
    const sid = it.selected_store_id || "custom";
    const sname = it.selected_store_name || "Direct";
    if (!usedStores.has(sid)) {
      usedStores.set(sid, { store_id: sid, store_name: sname, items: [], subtotal: 0, shipping: Number(it.shipping_display || 0) });
    }
    const entry = usedStores.get(sid);
    entry.items.push({ slot: it.slot, name: it.part.name, price, url: it.url || "" });
    entry.subtotal += price;
  }

  let splitShipping = 0;
  for (const [sid, entry] of usedStores.entries()) {
    const meta = snap.storesById.get(sid);
    const cfg = meta?.config || {};
    const freeAbove = Number(cfg.free_shipping_above || 0);
    const feeConv = convertPrice(snap, Number(cfg.shipping_fee || 0), meta?.currency || currency, currency);
    if (usedMode || (freeAbove > 0 && entry.subtotal >= freeAbove)) {
      entry.shipping = 0;
    } else if (entry.shipping === 0 && feeConv > 0) {
      entry.shipping = feeConv;
    }
    splitShipping += Number(entry.shipping || 0);
  }

  const discountAmt = Math.round(splitSubtotal * (Math.max(0, comboPct) / 100) * 100) / 100;
  const taxable = Math.max(0, splitSubtotal - discountAmt);
  const taxAmt = Math.round(taxable * (Math.max(0, taxPct) / 100) * 100) / 100;
  const splitTotal = Math.round((taxable + taxAmt + splitShipping) * 100) / 100;

  // Single-store comparison
  const candidateStoreIds = new Set();
  for (const it of resolvedItems) {
    for (const o of getOffersForRegion(it.part, region)) {
      if (o.in_stock) candidateStoreIds.add(o.store_id);
    }
  }
  const singleResults = [];
  for (const sid of candidateStoreIds) {
    let stSub = 0;
    let covered = 0;
    const missing = [];
    const meta = snap.storesById.get(sid);
    const stName = meta?.name || sid;
    for (const it of resolvedItems) {
      const off = getOffersForRegion(it.part, region).find((o) => o.store_id === sid && o.in_stock);
      if (off) {
        let pDisp = convertPrice(snap, off.price_native, off.currency, currency);
        if (usedMode) pDisp *= Number(it.part.used_multiplier || 0.72);
        stSub += pDisp;
        covered += 1;
      } else {
        missing.push(SLOT_LABELS[it.slot] || it.slot);
      }
    }
    if (covered === 0) continue;
    const cfg = meta?.config || {};
    const freeAbove = Number(cfg.free_shipping_above || 0);
    const ship = usedMode || (freeAbove > 0 && stSub >= freeAbove) ? 0 : convertPrice(snap, Number(cfg.shipping_fee || 0), meta?.currency || currency, currency);
    const stDisc = Math.round(stSub * (Math.max(0, comboPct) / 100) * 100) / 100;
    const stTax = Math.round((stSub - stDisc) * (Math.max(0, taxPct) / 100) * 100) / 100;
    const stTot = Math.round((stSub - stDisc + stTax + ship) * 100) / 100;
    singleResults.push({
      store_id: sid,
      store_name: stName,
      covered,
      total_parts: resolvedItems.length,
      missing,
      subtotal: Math.round(stSub * 100) / 100,
      shipping: Math.round(ship * 100) / 100,
      tax: stTax,
      discount: stDisc,
      total: stTot,
      delta_vs_split: covered === resolvedItems.length ? Math.round((stTot - splitTotal) * 100) / 100 : null,
    });
  }
  singleResults.sort((a, b) => (b.covered - a.covered) || (a.total - b.total));
  const fullCov = singleResults.filter((s) => s.covered === resolvedItems.length);
  const savings = fullCov.length ? Math.round((fullCov[0].total - splitTotal) * 100) / 100 : 0;

  return {
    currency,
    tax_pct: taxPct,
    combo_discount_pct: comboPct,
    split: {
      subtotal: Math.round(splitSubtotal * 100) / 100,
      shipping: Math.round(splitShipping * 100) / 100,
      discount: discountAmt,
      tax: taxAmt,
      total: splitTotal,
      store_count: usedStores.size,
      stores: [...usedStores.values()],
    },
    single_stores: singleResults.slice(0, 5),
    savings_vs_best_single: savings,
  };
}

function queryPartsInternal(snap, params) {
  const category = String(params.category || "all").toLowerCase();
  const q = String(params.q || "").trim().toLowerCase();
  const region = String(params.region || "IN").toUpperCase();
  const currency = String(params.currency || REGION_CURRENCY[region] || "INR").toUpperCase();
  const inStock = params.in_stock === true || params.in_stock === "1" || params.in_stock === "true";
  const dealsOnly = params.deals_only === true || params.deals_only === "1" || params.deals_only === "true";
  const color = String(params.color || "any").toLowerCase();
  const brand = String(params.brand || "any");
  const socket = String(params.socket || "any");
  const ddrType = String(params.ddr_type || "any");
  const formFactor = String(params.form_factor || "any");
  const minPrice = params.min_price !== undefined && params.min_price !== "" && params.min_price !== null ? Number(params.min_price) : null;
  const maxPrice = params.max_price !== undefined && params.max_price !== "" && params.max_price !== null ? Number(params.max_price) : null;
  const usedMode = params.used_mode === true || params.used_mode === "1" || params.used_mode === "true";
  const sort = String(params.sort || "value");
  const page = Math.max(1, Number(params.page || 1));
  const limit = params.all_items ? 100000 : Math.min(200, Math.max(1, Number(params.limit || 60)));
  const includeLaptops = params.include_laptops === true || params.include_laptops === "1";

  const facets = { brands: new Set(), sockets: new Set(), ddr_types: new Set() };
  const items = [];

  for (const rawPart of getAllParts(snap)) {
    if (category === "all") {
      if (!includeLaptops && rawPart.category === "laptop") continue;
    } else if (rawPart.category !== category) {
      continue;
    }

    const enriched = enrichPartWithOffer(snap, rawPart, region, currency, usedMode);
    if (!enriched || enriched.best_price <= 0) continue;

    if (enriched.brand) facets.brands.add(enriched.brand);
    if (enriched.specs?.socket) facets.sockets.add(String(enriched.specs.socket));
    if (enriched.specs?.ddr_type) facets.ddr_types.add(String(enriched.specs.ddr_type));

    if (inStock && !enriched.in_stock) continue;
    if (dealsOnly && !enriched.deal_badge) continue;
    if (minPrice !== null && enriched.best_price < minPrice) continue;
    if (maxPrice !== null && enriched.best_price > maxPrice) continue;

    if (q) {
      const hay = `${enriched.name} ${enriched.brand} ${JSON.stringify(enriched.specs || {})}`.toLowerCase();
      const tokens = q.split(/\s+/).filter(Boolean);
      if (!tokens.every((t) => hay.includes(t))) continue;
    }
    if (color !== "any") {
      if (color === "rgb") {
        if (!enriched.has_rgb) continue;
      } else if (color === "sff") {
        if (!enriched.sff_friendly) continue;
      } else if (String(enriched.color || "black").toLowerCase() !== color) {
        continue;
      }
    }
    if (brand !== "any" && String(enriched.brand || "").toLowerCase() !== brand.toLowerCase()) continue;
    if (socket !== "any" && String(enriched.specs?.socket || "") !== socket) continue;
    if (ddrType !== "any" && String(enriched.specs?.ddr_type || "") !== ddrType) continue;
    if (formFactor !== "any" && String(enriched.specs?.form_factor || "") !== formFactor) continue;

    items.push(enriched);
  }

  let filtered = items;
  if (params.compat_parts && category !== "all" && category !== "laptop") {
    try {
      const bSpec = typeof params.compat_parts === "string" ? JSON.parse(params.compat_parts) : params.compat_parts;
      const { resolvedDict } = resolveBuildParts(snap, bSpec, region, currency, usedMode);
      filtered = items.filter((it) => {
        const trial = { ...resolvedDict, [category]: it };
        return analyzeCompatibility(trial).error_count === 0;
      });
    } catch {
      // ignore invalid compat filter
    }
  }

  if (sort === "price_asc") filtered.sort((a, b) => (Number(!a.in_stock) - Number(!b.in_stock)) || (a.best_price - b.best_price));
  else if (sort === "price_desc") filtered.sort((a, b) => b.best_price - a.best_price);
  else if (sort === "perf") filtered.sort((a, b) => (b.perf_score - a.perf_score) || (a.best_price - b.best_price));
  else if (sort === "discount") filtered.sort((a, b) => (b.discount_pct - a.discount_pct) || (Number(!a.deal_badge) - Number(!b.deal_badge)) || (a.best_price - b.best_price));
  else if (sort === "cost_per_fps") filtered.sort((a, b) => (Number(a.cost_per_fps <= 0) - Number(b.cost_per_fps <= 0)) || ((a.cost_per_fps || 1e9) - (b.cost_per_fps || 1e9)));
  else filtered.sort((a, b) => (b.value_score - a.value_score) || (Number(!a.in_stock) - Number(!b.in_stock)) || (a.best_price - b.best_price));

  const total = filtered.length;
  const paged = params.all_items ? filtered : filtered.slice((page - 1) * limit, (page - 1) * limit + limit);

  return {
    items: paged,
    total,
    page,
    limit,
    last_synced: snap.lastSynced,
    facets: {
      brands: [...facets.brands].sort(),
      sockets: [...facets.sockets].sort(),
      ddr_types: [...facets.ddr_types].sort(),
    },
  };
}

function recommendMonitorsAndPeripherals(snap, resolvedParts, perf, region, currency) {
  const avg1440 = perf.avg_fps["1440p"] || 0;
  const avg4k = perf.avg_fps["4K"] || 0;
  let targetRes = "1080p";
  let reason = "A fast 1080p 144–180Hz IPS display maximizes visual smoothness and value for this GPU.";
  if (avg4k >= 75) {
    targetRes = "4K";
    reason = `Your rig averages ~${Math.floor(avg4k)} FPS at 4K — pair it with a 4K 144–240Hz OLED/IPS monitor.`;
  } else if (avg1440 >= 85) {
    targetRes = "1440p";
    reason = `Your rig hits ~${Math.floor(avg1440)} FPS at 1440p — a 1440p 180Hz+ IPS/OLED display is the sweet spot.`;
  }

  const monitorsRes = queryPartsInternal(snap, { category: "monitor", region, currency, in_stock: true, sort: "value", limit: 50 }).items;
  let matched = monitorsRes.filter((m) => String(m.specs?.resolution || "").includes(targetRes)).slice(0, 3);
  if (matched.length < 3) matched = monitorsRes.slice(0, 3);

  const caseColor = resolvedParts.case?.color || "black";
  const pickTheme = (cat) => {
    const items = queryPartsInternal(snap, { category: cat, region, currency, in_stock: true, sort: "value", limit: 12 }).items;
    if (!items.length) return null;
    return items.find((i) => i.color === caseColor) || items[0];
  };

  return {
    target_resolution: targetRes,
    reason,
    monitors: matched,
    keyboard: pickTheme("keyboard"),
    mouse: pickTheme("mouse"),
    headset: pickTheme("headset"),
  };
}

function generateUpgradeAdvisor(snap, resolvedParts, region, currency, usedMode = false) {
  const suggestions = [];
  const { cpu, gpu, motherboard: mobo, ram, storage, psu } = resolvedParts;
  const psuW = Number(psu?.specs?.wattage || 0);

  if (gpu) {
    const curP = Number(gpu.perf_score || 0);
    const curEnr = enrichPartWithOffer(snap, gpu, region, currency, usedMode);
    const curCost = curEnr?.best_price || 0;
    const cands = queryPartsInternal(snap, { category: "gpu", region, currency, used_mode: usedMode, sort: "perf", limit: 40 }).items;
    const better = cands.filter((c) => c.id !== gpu.id && c.perf_score >= curP * 1.18).sort((a, b) => a.best_price - b.best_price);
    if (better.length) {
      const target = better[0];
      const gain = Math.round(((target.perf_score / Math.max(curP, 1)) - 1) * 820) / 10;
      const needPsu = psuW > 0 && Number(target.specs?.tdp_watts || 200) + Number(cpu?.tdp_watts || 65) + 180 > psuW;
      suggestions.push({
        slot: "gpu",
        tier: "Biggest FPS Jump",
        current_name: gpu.name,
        target_part: target,
        delta_cost: Math.round(target.best_price - curCost),
        currency,
        est_gain_pct: gain,
        note: `~+${gain}% raster FPS & ${target.specs?.vram_gb || "?"}GB VRAM.${needPsu ? " May also need a PSU upgrade." : ""}`,
        requires_psu: needPsu,
      });
    }
  }

  if (cpu && mobo) {
    const curP = Number(cpu.perf_score || 0);
    const sock = String(mobo.specs?.socket || "");
    const curEnr = enrichPartWithOffer(snap, cpu, region, currency, usedMode);
    const curCost = curEnr?.best_price || 0;
    const cands = queryPartsInternal(snap, { category: "cpu", region, currency, socket: sock || "any", used_mode: usedMode, sort: "perf", limit: 30 }).items;
    const better = cands.filter((c) => c.id !== cpu.id && c.perf_score >= curP * 1.12).sort((a, b) => a.best_price - b.best_price);
    if (better.length) {
      const target = better[0];
      const gain = Math.round(((target.perf_score / Math.max(curP, 1)) - 1) * 550) / 10;
      suggestions.push({
        slot: "cpu",
        tier: sock ? `Drop-in ${sock} Upgrade` : "CPU Upgrade",
        current_name: cpu.name,
        target_part: target,
        delta_cost: Math.round(target.best_price - curCost),
        currency,
        est_gain_pct: gain,
        note: "No motherboard swap needed! Strong boost to 1% lows and esports FPS.",
        requires_psu: false,
      });
    }
  }

  if (ram && Number(ram.specs?.capacity_gb || 16) < 32) {
    const ddr = String(ram.specs?.ddr_type || "DDR4");
    const curEnr = enrichPartWithOffer(snap, ram, region, currency, usedMode);
    const curCost = curEnr?.best_price || 0;
    const cands = queryPartsInternal(snap, { category: "ram", region, currency, ddr_type: ddr, used_mode: usedMode, sort: "price_asc", limit: 30 }).items;
    const better = cands.filter((c) => Number(c.specs?.capacity_gb || 0) >= 32 && Number(c.specs?.sticks || 2) === 2);
    if (better.length) {
      suggestions.push({
        slot: "ram",
        tier: "Multitasking & Stability",
        current_name: ram.name,
        target_part: better[0],
        delta_cost: Math.round(better[0].best_price - curCost),
        currency,
        est_gain_pct: 8.0,
        note: `Step up to 32GB ${ddr} for modern AAA games, modding, and heavy browser tabs.`,
        requires_psu: false,
      });
    }
  } else if (storage && Number(storage.specs?.capacity_gb || 0) <= 1000) {
    const curEnr = enrichPartWithOffer(snap, storage, region, currency, usedMode);
    const curCost = curEnr?.best_price || 0;
    const cands = queryPartsInternal(snap, { category: "storage", region, currency, used_mode: usedMode, sort: "price_asc", limit: 30 }).items;
    const better = cands.filter((c) => Number(c.specs?.capacity_gb || 0) >= 2000 && String(c.specs?.interface || "").includes("NVMe"));
    if (better.length) {
      suggestions.push({
        slot: "storage",
        tier: "Storage Expansion",
        current_name: storage.name,
        target_part: better[0],
        delta_cost: Math.round(better[0].best_price - curCost),
        currency,
        est_gain_pct: 0,
        note: "Double your game library capacity to 2TB fast NVMe Gen4.",
        requires_psu: false,
      });
    }
  }

  return suggestions.slice(0, 3);
}

function generateDynamicChecklist(resolvedParts) {
  const { cpu, gpu, motherboard: mobo, ram, storage, psu, case: pcCase, cooler, monitor } = resolvedParts;
  const cpuSock = String(cpu?.specs?.socket || "");
  const ddrType = String(ram?.specs?.ddr_type || "");
  const sticks = Number(ram?.specs?.sticks || 2);
  const coolerType = cooler ? String(cooler.specs?.type || "Air") : "Stock";
  const gpuConn = String(gpu?.specs?.power_connector || "");
  const biosNote = String(cpu?.specs?.bios_note || "");
  const m2Iface = String(storage?.specs?.interface || "");

  const biosItems = [
    {
      id: "bios_mem",
      text:
        cpuSock === "AM5"
          ? `Enable AMD EXPO profile for ${ram?.specs?.speed_mts || 6000} MT/s + Memory Context Restore for faster AM5 boot times.`
          : `Enable ${ddrType === "DDR4" || ddrType === "DDR5" ? "XMP" : "XMP/EXPO"} memory profile in BIOS so RAM runs at rated speed.`,
      highlight: true,
    },
    { id: "bios_rebar", text: "Enable Above 4G Decoding + Resizable BAR (Smart Access Memory) for free gaming FPS uplift." },
    { id: "bios_fan", text: "Set PWM fan curves to Silent/Balanced mode and verify idle CPU temp is under 50°C." },
  ];
  if (cpuSock === "LGA1700" && cpu && String(cpu.name).includes("14")) {
    biosItems.push({
      id: "bios_intel_pl",
      text: "Verify Intel Default Power Limits (PL1/PL2) and latest microcode BIOS 0x12B are active.",
      highlight: true,
    });
  }

  return [
    {
      id: "prep",
      title: "1. Pre-Build Prep & Workspace",
      items: [
        { id: "prep_tools", text: "Gather PH2 magnetic screwdriver, zip ties, USB flash drive (FAT32 for BIOS), and anti-static mat." },
        { id: "prep_inspect", text: "Inspect motherboard socket pins, GPU PCB, and tempered glass case panels before unboxing everything." },
        { id: "prep_bios_usb", text: `Prepare latest BIOS on USB drive — ${biosNote || "good practice for stability and RAM compatibility."}`, highlight: Boolean(biosNote) },
      ],
    },
    {
      id: "bench",
      title: "2. Motherboard & Core Assembly",
      items: [
        { id: "bench_cpu", text: `Install ${cpu ? cpu.name : "CPU"} gently aligning the golden triangle corner marker (zero force on pins).` },
        {
          id: "bench_ram",
          text:
            sticks === 2 && Number(mobo?.specs?.ram_slots || 4) >= 4
              ? `Install ${sticks}-stick ${ddrType} kit into slots A2 & B2 (2nd and 4th from CPU) for dual-channel stability.`
              : `Firmly seat ${ram ? ram.name : "RAM"} until side latches click cleanly.`,
        },
        {
          id: "bench_nvme",
          text: m2Iface.includes("NVMe")
            ? `Install ${storage.name} in the top CPU-linked M2_1 slot and remove the blue protective film from the heatsink thermal pad.`
            : "Mount SATA/HDD storage drives and route SATA data + power cables.",
        },
        {
          id: "bench_cooler_pre",
          text:
            coolerType === "AIO"
              ? `Remove the plastic peel sticker from ${cooler.name} coldplate before mounting the pump block!`
              : `Peel protective plastic off the cooler base and apply a pea/X pattern of thermal paste (${cooler ? cooler.name : "stock cooler"}).`,
          highlight: true,
        },
      ],
    },
    {
      id: "case_power",
      title: "3. Case Mounting & Power Routing",
      items: [
        { id: "case_standoffs", text: `Verify brass standoffs in ${pcCase ? pcCase.name : "your case"} match ${mobo?.specs?.form_factor || "ATX"} motherboard holes.` },
        { id: "case_psu", text: `Mount ${psu ? psu.name : "PSU"} with intake fan facing filtered vent; pre-plug 24-pin ATX, 8-pin EPS CPU, and GPU power cables.` },
        {
          id: "case_aio_rad",
          text:
            coolerType === "AIO"
              ? `Mount ${cooler?.specs?.rad_size_mm || 240}mm AIO radiator higher than the pump block (top exhaust preferred) and plug pump cable into AIO_PUMP header.`
              : "Connect CPU fan(s) to CPU_FAN header and case fans to SYS_FAN/CHA_FAN headers.",
        },
        { id: "case_front_panel", text: "Connect front panel USB-C, USB 3.0, HD Audio, and tiny Power/Reset switch headers." },
      ],
    },
    {
      id: "gpu_final",
      title: "4. GPU Installation & Final Check",
      items: [
        { id: "gpu_slot", text: `Seat ${gpu ? gpu.name : "GPU"} into top metal-reinforced PCIe x16 slot until the retention tab clicks.` },
        {
          id: "gpu_power",
          text:
            gpuConn === "12V-2x6" || gpuConn === "12VHPWR"
              ? `CRITICAL: Fully seat the ${gpuConn} connector flush with zero gap, and keep at least 35mm straight cable run before bending.`
              : `Connect separate PCIe power cables (${gpuConn || "8-pin"}) from PSU to GPU — avoid daisy-chaining if possible.`,
          highlight: gpuConn === "12V-2x6" || gpuConn === "12VHPWR",
        },
        { id: "gpu_hdmi_dp", text: "Plug your monitor DisplayPort/HDMI cable into the GRAPHICS CARD (horizontal ports), not the motherboard I/O!" },
      ],
    },
    { id: "bios", title: "5. First Boot & BIOS Tuning", items: biosItems },
    {
      id: "os_test",
      title: "6. OS, Drivers & Stress Testing",
      items: [
        { id: "os_drivers", text: "Install motherboard chipset drivers first, then latest GPU driver (NVIDIA/AMD/Intel) and Windows updates." },
        {
          id: "os_hz",
          text: monitor
            ? `Set Windows Display refresh rate to ${monitor.specs?.refresh_hz || 144}Hz and enable G-Sync/FreeSync.`
            : "Set Windows Display refresh rate to your monitor's maximum Hz (it defaults to 60Hz!).",
        },
        { id: "os_stress", text: "Run 15 min Cinebench / 3DMark / OCCT while watching temps in HWiNFO64 to confirm stable clocks & cooling." },
      ],
    },
  ];
}

function runFullAnalysis(snap, payload) {
  const partsSpec = payload?.parts || {};
  const region = REGION_CURRENCY[String(payload?.region || "IN").toUpperCase()] ? String(payload.region).toUpperCase() : "IN";
  const currency = CURRENCY_SYMBOL[String(payload?.currency || "").toUpperCase()] ? String(payload.currency).toUpperCase() : REGION_CURRENCY[region];
  const resolution = String(payload?.resolution || "1440p");
  const upscaling = String(payload?.upscaling || "off");
  const frameGen = Boolean(payload?.frame_gen);
  const usedMode = Boolean(payload?.used_mode);
  const taxPct = Number(payload?.tax_pct || 0);
  const comboPct = Number(payload?.combo_pct || 0);

  const { resolvedDict, resolvedItems, subtotal } = resolveBuildParts(snap, partsSpec, region, currency, usedMode);
  const compat = analyzeCompatibility(resolvedDict, usedMode);
  const perf = analyzePerformance(resolvedDict, subtotal, resolution, upscaling, frameGen);
  const cart = optimizeCart(snap, resolvedItems, region, currency, taxPct, comboPct, usedMode);
  const monitors = recommendMonitorsAndPeripherals(snap, resolvedDict, perf, region, currency);
  const upgrades = generateUpgradeAdvisor(snap, resolvedDict, region, currency, usedMode);
  const checklist = generateDynamicChecklist(resolvedDict);

  return {
    region,
    currency,
    used_mode: usedMode,
    subtotal,
    last_synced: snap.lastSynced,
    resolved_items: resolvedItems,
    compatibility: compat,
    performance: perf,
    cart,
    monitor_matches: monitors,
    upgrades,
    checklist,
  };
}

// --- Client-Side Smart Budget Auto-Builder ---

function aestheticBonus(part, aesthetic) {
  if (!aesthetic || aesthetic === "any") return 1.0;
  const col = String(part.color || "black").toLowerCase();
  if (aesthetic === "white") return col === "white" ? 1.32 : 0.9;
  if (aesthetic === "black") return col === "black" && !part.has_rgb ? 1.18 : 0.96;
  if (aesthetic === "rgb") return part.has_rgb ? 1.24 : 0.94;
  if (aesthetic === "wood") return col === "wood" ? 1.38 : 1.0;
  if (aesthetic === "sff") return part.sff_friendly ? 1.28 : 0.85;
  return 1.0;
}

function scorePartForOptimizer(part, useCase, variant, aesthetic, quietPrio, futurePrio, aesPrio) {
  const perf = Number(part.perf_score || 0);
  const work = Number(part.work_score || 0);
  const cat = part.category;
  let base;
  if (useCase === "video_3d" || useCase === "silent_workstation") {
    base = perf * 0.35 + work * 0.65;
  } else if (useCase === "ai_llm" && cat === "gpu") {
    const vram = Number(part.specs?.vram_gb || 8);
    const ai = Number(part.specs?.cuda_ai_score || perf * 0.7);
    base = ai * 0.55 + vram * 24 + work * 0.2;
  } else if (useCase === "ai_llm" && cat === "ram") {
    base = perf * 0.3 + Number(part.specs?.capacity_gb || 16) * 14;
  } else {
    base = perf * 0.82 + work * 0.18;
  }

  if (cat === "cpu" && futurePrio > 0.35) {
    const sock = String(part.specs?.socket || "");
    if (sock === "AM5") base *= variant === "future_proof" ? 1.18 : 1.08;
    else if (sock === "LGA1851") base *= 1.05;
    else if (sock === "AM4") base *= variant === "future_proof" ? 0.86 : 0.96;
  }
  if (cat === "gpu" && useCase === "4k_gaming") base += Number(part.specs?.vram_gb || 8) * 10;
  if (cat === "psu") {
    const tier = String(part.specs?.tier || "C");
    if (tier === "S") base *= 1.25;
    else if (tier === "A") base *= 1.15;
    if (part.specs?.atx_version === "3.0" || part.specs?.atx_version === "3.1") base *= 1.12;
  }
  if (cat === "cooler") {
    base *= 1.0 + (32 - Number(part.specs?.noise_dba || 30)) * 0.025 * quietPrio;
  }
  if (cat === "case") {
    base *= 1.0 + (Number(part.specs?.airflow_score || 7) - 7) * 0.06;
  }
  const am = aestheticBonus(part, aesthetic);
  if (am !== 1.0) base *= 1.0 + (am - 1.0) * (0.4 + aesPrio * 0.9);
  return base;
}

function brandOk(part, wanted) {
  if (!wanted || wanted === "any") return true;
  const b = String(part.brand || "").toLowerCase();
  const n = String(part.name || "").toLowerCase();
  const w = wanted.toLowerCase();
  if (w === "nvidia") return n.includes("rtx") || n.includes("geforce") || b === "nvidia";
  if (w === "amd") return n.includes("radeon") || n.includes("rx ") || n.includes("ryzen") || b === "amd";
  if (w === "intel") return n.includes("intel") || n.includes("arc ") || b === "intel";
  return b === w;
}

function buildSingleVariant(snap, catalog, budget, region, currency, useCase, variant, priorities, constraints) {
  const profile = USE_CASE_PROFILES[useCase] || USE_CASE_PROFILES["1440p_gaming"];
  const splits = { ...profile.splits };

  const gpuCpuSlider = Number(priorities.gpu_vs_cpu ?? 60) / 100;
  const quietPrio = Number(priorities.quiet_thermals ?? 50) / 100;
  let futurePrio = Number(priorities.future_proof ?? 55) / 100;
  const aesPrio = Number(priorities.aesthetics ?? 35) / 100;

  let deltaGpu = (gpuCpuSlider - 0.5) * 0.14;
  if (variant === "max_perf") {
    deltaGpu += 0.05;
    futurePrio = Math.max(0.15, futurePrio - 0.25);
  } else if (variant === "future_proof") {
    deltaGpu -= 0.05;
    futurePrio = Math.min(1.0, futurePrio + 0.35);
    splits.motherboard += 0.02;
    splits.psu += 0.02;
    splits.ram += 0.01;
  }

  splits.gpu = Math.max(0.22, Math.min(0.54, splits.gpu + deltaGpu));
  splits.cpu = Math.max(0.11, Math.min(0.34, splits.cpu - deltaGpu * 0.65));
  const totalW = Object.values(splits).reduce((a, b) => a + b, 0);
  for (const k of Object.keys(splits)) splits[k] /= totalW;

  const cpuBrand = constraints.cpu_brand || "any";
  const gpuBrand = constraints.gpu_brand || "any";
  const aesthetic = constraints.aesthetic || "any";
  const lockedIds = constraints.locked_parts || {};
  const includeMonitor = Boolean(constraints.include_monitor);
  const includePeripherals = Boolean(constraints.include_peripherals);
  const usedMode = Boolean(constraints.used_mode);
  const isSff = useCase === "sff_itx" || aesthetic === "sff";

  const selected = {};
  let spent = 0;

  for (const [slot, pid] of Object.entries(lockedIds)) {
    if (!pid || slot === "laptop") continue;
    let found = (catalog[slot] || []).find((p) => p.id === pid);
    if (!found) {
      const raw = getPartById(snap, pid);
      if (raw && raw.category !== "laptop") found = enrichPartWithOffer(snap, raw, region, currency, usedMode);
    }
    if (found && found.best_price > 0) {
      selected[slot] = found;
      spent += Number(found.best_price);
    }
  }

  let coreBudget = Math.max(0, budget - spent);

  if (includeMonitor && !selected.monitor && catalog.monitor?.length) {
    const monTarget = Math.min(coreBudget * 0.22, Math.max(coreBudget * 0.14, currency === "INR" ? 12000 : 140));
    let cands = catalog.monitor.filter((m) => m.best_price <= monTarget * 1.15);
    if (!cands.length) cands = [...catalog.monitor].sort((a, b) => a.best_price - b.best_price).slice(0, 3);
    cands.sort((a, b) => (b.perf_score / Math.max(b.best_price, 1)) - (a.perf_score / Math.max(a.best_price, 1)));
    selected.monitor = cands[0];
    coreBudget = Math.max(0, coreBudget - selected.monitor.best_price);
  }

  if (includePeripherals) {
    for (const [pCat, pFrac] of [["keyboard", 0.04], ["mouse", 0.03], ["headset", 0.03]]) {
      if (selected[pCat] || !catalog[pCat]?.length) continue;
      const pLim = coreBudget * pFrac * 1.4;
      const cands = [...catalog[pCat]].sort((a, b) => a.best_price - b.best_price);
      const fit = cands.filter((x) => x.best_price <= pLim);
      const pick = fit.length ? fit.reduce((best, x) => (x.perf_score > best.perf_score ? x : best), fit[0]) : cands[0];
      selected[pCat] = pick;
      coreBudget = Math.max(0, coreBudget - pick.best_price);
    }
  }

  const remSlots = CORE_DESKTOP_SLOTS.filter((s) => !selected[s] && catalog[s]?.length);
  const remW = remSlots.reduce((acc, s) => acc + splits[s], 0);
  const targets = {};
  for (const s of remSlots) targets[s] = remW > 0 ? Math.max(0, coreBudget * (splits[s] / remW)) : 0;

  const pickBest = (candidates, maxPrice, preferHighPerf = true) => {
    if (!candidates?.length) return null;
    const under = candidates.filter((c) => c.best_price <= maxPrice * 1.05);
    const pool = under.length ? under : [...candidates].sort((a, b) => a.best_price - b.best_price).slice(0, 4);
    let best = pool[0];
    let bestVal = -Infinity;
    for (const p of pool) {
      const s = scorePartForOptimizer(p, useCase, variant, aesthetic, quietPrio, futurePrio, aesPrio);
      const val = preferHighPerf ? s : s / Math.max(Math.pow(p.best_price, 0.25), 1);
      if (val > bestVal) {
        bestVal = val;
        best = p;
      }
    }
    return best;
  };

  let lockedSock = selected.motherboard?.specs?.socket || selected.cpu?.specs?.socket || null;
  let lockedDdr = selected.motherboard?.specs?.ddr_type || selected.ram?.specs?.ddr_type || null;

  // 1. CPU
  if (!selected.cpu && catalog.cpu?.length) {
    let cands = catalog.cpu.filter((c) => brandOk(c, cpuBrand));
    if (!cands.length) cands = [...catalog.cpu];
    if (lockedSock) {
      const sc = cands.filter((c) => String(c.specs?.socket || "") === String(lockedSock));
      if (sc.length) cands = sc;
    }
    if (lockedDdr) {
      const dc = cands.filter((c) => (c.specs?.ddr_support || []).map(String).includes(String(lockedDdr)));
      if (dc.length) cands = dc;
    }
    const availMoboSocks = new Set((catalog.motherboard || []).map((m) => String(m.specs?.socket || "")).filter(Boolean));
    if (availMoboSocks.size) {
      const compat = cands.filter((c) => availMoboSocks.has(String(c.specs?.socket || "")));
      if (compat.length) cands = compat;
    }
    if (isSff && catalog.motherboard?.length) {
      const itxSocks = new Set(catalog.motherboard.filter((m) => m.specs?.form_factor === "ITX").map((m) => String(m.specs?.socket || "")));
      const sc = cands.filter((c) => itxSocks.has(String(c.specs?.socket || "")));
      if (sc.length) cands = sc;
    }
    const picked = pickBest(cands, targets.cpu ?? coreBudget * 0.2, true);
    if (picked) selected.cpu = picked;
  }

  const cpu = selected.cpu || null;
  const cpuSock = String(cpu?.specs?.socket || lockedSock || "");

  // 2. GPU
  if (!selected.gpu && catalog.gpu?.length) {
    let cands = catalog.gpu.filter((g) => brandOk(g, gpuBrand));
    if (!cands.length) cands = [...catalog.gpu];
    if (isSff) {
      const sc = cands.filter((g) => Number(g.specs?.length_mm || 350) <= 325);
      if (sc.length) cands = sc;
    }
    const picked = pickBest(cands, targets.gpu ?? coreBudget * 0.4, true);
    if (picked) selected.gpu = picked;
  }

  const gpu = selected.gpu || null;

  // 3. Motherboard
  if (!selected.motherboard && catalog.motherboard?.length) {
    let cands = cpuSock ? catalog.motherboard.filter((m) => String(m.specs?.socket || "") === cpuSock) : [...catalog.motherboard];
    if (lockedDdr) {
      const dc = cands.filter((m) => String(m.specs?.ddr_type || "") === String(lockedDdr));
      if (dc.length) cands = dc;
    }
    if (isSff) {
      const ic = cands.filter((m) => m.specs?.form_factor === "ITX");
      if (ic.length) cands = ic;
    }
    if (selected.case) {
      const caseFfs = (selected.case.specs?.form_factors || []).map(String);
      const cc = cands.filter((m) => caseFfs.includes(String(m.specs?.form_factor || "")));
      if (cc.length) cands = cc;
    }
    if (!cands.length) cands = [...catalog.motherboard];
    const picked = pickBest(cands, targets.motherboard ?? coreBudget * 0.12, variant === "future_proof");
    if (picked) selected.motherboard = picked;
  }

  const mobo = selected.motherboard || null;
  const moboDdr = String(mobo?.specs?.ddr_type || lockedDdr || cpu?.specs?.ddr_support?.[0] || "");
  const moboFf = String(mobo?.specs?.form_factor || "ATX");
  const moboRamSlots = Number(mobo?.specs?.ram_slots || 4);

  // 4. RAM
  if (!selected.ram && catalog.ram?.length) {
    let cands = catalog.ram.filter(
      (r) => (!moboDdr || String(r.specs?.ddr_type || "") === moboDdr) && Number(r.specs?.sticks || 2) <= moboRamSlots
    );
    if (!cands.length) cands = [...catalog.ram];
    const dc = cands.filter((r) => Number(r.specs?.sticks || 2) === 2);
    if (dc.length) cands = dc;
    if (useCase === "ai_llm" || useCase === "video_3d" || variant === "future_proof") {
      const c32 = cands.filter((r) => Number(r.specs?.capacity_gb || 16) >= 32);
      if (c32.length && Math.min(...c32.map((x) => x.best_price)) <= (targets.ram ?? 999999) * 1.45) cands = c32;
    }
    const picked = pickBest(cands, targets.ram ?? coreBudget * 0.08, true);
    if (picked) selected.ram = picked;
  }

  // 5. Storage
  if (!selected.storage && catalog.storage?.length) {
    const nvme = catalog.storage.filter((s) => String(s.specs?.interface || "").includes("NVMe"));
    const picked = pickBest(nvme.length ? nvme : catalog.storage, targets.storage ?? coreBudget * 0.07, true);
    if (picked) selected.storage = picked;
  }

  // 6. Case
  const gpuLen = Number(gpu?.specs?.length_mm || 250);
  if (!selected.case && catalog.case?.length) {
    let cands = catalog.case.filter(
      (c) =>
        (!moboFf || (c.specs?.form_factors || ["ATX", "mATX", "ITX"]).map(String).includes(moboFf)) &&
        Number(c.specs?.max_gpu_mm || 350) >= gpuLen
    );
    if (isSff) {
      const sc = cands.filter((c) => c.sff_friendly);
      if (sc.length) cands = sc;
    }
    if (!cands.length) cands = catalog.case.filter((c) => (c.specs?.form_factors || []).map(String).includes(moboFf));
    if (!cands.length) cands = [...catalog.case];
    const picked = pickBest(cands, targets.case ?? coreBudget * 0.06, variant === "future_proof");
    if (picked) selected.case = picked;
  }

  const pcCase = selected.case || null;
  const caseMaxCooler = Number(pcCase?.specs?.max_cooler_mm || 165);
  const caseRads = (pcCase?.specs?.rad_support || ["240", "360"]).map(String);
  const casePsuFf = String(pcCase?.specs?.psu_form_factor || "ATX");

  // 7. Cooler
  if (!selected.cooler && catalog.cooler?.length) {
    const cpuMaxW = Number(cpu?.specs?.max_power_w || cpu?.tdp_watts || 90);
    let cands = catalog.cooler.filter((cl) => {
      const socks = (cl.specs?.sockets || []).map(String);
      if (cpuSock && socks.length && !socks.includes(cpuSock)) return false;
      if (Number(cl.specs?.tdp_capacity_w || 150) < cpuMaxW) return false;
      if (cl.specs?.type === "Air" && Number(cl.specs?.height_mm || 0) > caseMaxCooler) return false;
      if (cl.specs?.type === "AIO" && !caseRads.includes(String(cl.specs?.rad_size_mm || 0))) return false;
      return true;
    });
    if (!cands.length) {
      cands = catalog.cooler.filter(
        (cl) =>
          (cl.specs?.type === "Air" && Number(cl.specs?.height_mm || 0) <= caseMaxCooler) ||
          (cl.specs?.type === "AIO" && caseRads.includes(String(cl.specs?.rad_size_mm || 0)))
      );
      if (!cands.length) cands = [...catalog.cooler];
    }
    if (cands.length) {
      const incCooler = Boolean(cpu?.specs?.included_cooler);
      const estSoFar = Object.values(selected).reduce((a, v) => a + Number(v.best_price || 0), 0);
      const minCoolerP = Math.min(...cands.map((c) => c.best_price));
      if (!(incCooler && estSoFar + minCoolerP > budget * 0.99 && variant !== "future_proof")) {
        const picked = pickBest(cands, targets.cooler ?? coreBudget * 0.04, quietPrio > 0.6 || cpuMaxW >= 160);
        if (picked) selected.cooler = picked;
      }
    }
  }

  // 8. PSU
  if (!selected.psu && catalog.psu?.length) {
    const recW = analyzeCompatibility(selected).power.recommended_psu_w;
    const gpuTdp = Number(gpu?.tdp_watts || 0);
    let cands = catalog.psu.filter(
      (p) =>
        Number(p.specs?.wattage || 0) >= recW &&
        (casePsuFf !== "SFX" || p.specs?.form_factor === "SFX" || p.specs?.form_factor === "SFX-L")
    );
    if (!cands.length) {
      const ffMatch = catalog.psu.filter((p) => casePsuFf !== "SFX" || p.specs?.form_factor === "SFX" || p.specs?.form_factor === "SFX-L");
      cands = [...(ffMatch.length ? ffMatch : catalog.psu)].sort((a, b) => Number(b.specs?.wattage || 0) - Number(a.specs?.wattage || 0)).slice(0, 3);
    }
    if (gpuTdp >= 220) {
      const goodTier = cands.filter((p) => ["S", "A", "B"].includes(p.specs?.tier));
      if (goodTier.length) cands = goodTier;
    }
    if (variant === "future_proof") {
      const atx3 = cands.filter((p) => p.specs?.atx_version === "3.0" || p.specs?.atx_version === "3.1");
      if (atx3.length) cands = atx3;
    }
    if (cands.length) {
      const picked = pickBest(cands, Math.max(targets.psu ?? coreBudget * 0.07, Math.min(...cands.map((c) => c.best_price))), variant === "future_proof");
      if (picked) selected.psu = picked;
    }
  }

  const currentTotal = () => Object.values(selected).reduce((a, v) => a + Number(v?.best_price || 0), 0);

  // Iterative downgrade pass if over budget
  const downgradeOrder = ["cooler", "case", "storage", "motherboard", "ram", "cpu", "gpu", "psu"];
  for (let pass = 0; pass < 16; pass++) {
    if (currentTotal() <= budget * 1.005) break;
    let improved = false;
    for (const slot of downgradeOrder) {
      if (lockedIds[slot] || !selected[slot]) continue;
      const cur = selected[slot];
      let cheaper = (catalog[slot] || []).filter((c) => c.best_price < cur.best_price * 0.96);
      if (slot === "gpu") cheaper = cheaper.filter((c) => brandOk(c, gpuBrand));
      if (slot === "cpu") cheaper = cheaper.filter((c) => brandOk(c, cpuBrand) && String(c.specs?.socket || "") === cpuSock);
      if (slot === "motherboard") cheaper = cheaper.filter((c) => String(c.specs?.socket || "") === cpuSock && String(c.specs?.ddr_type || "") === moboDdr);
      if (slot === "ram") cheaper = cheaper.filter((c) => String(c.specs?.ddr_type || "") === moboDdr);
      if (slot === "case") cheaper = cheaper.filter((c) => (c.specs?.form_factors || []).map(String).includes(moboFf));
      cheaper.sort((a, b) => b.best_price - a.best_price);
      for (const cand of cheaper.slice(0, 8)) {
        const trial = { ...selected, [slot]: cand };
        if (analyzeCompatibility(trial).error_count === 0) {
          selected[slot] = cand;
          improved = true;
          break;
        }
      }
      if (improved && currentTotal() <= budget * 1.005) break;
    }
    if (!improved) break;
  }

  // Iterative upgrade pass if under budget
  const upgradeOrder =
    variant === "future_proof"
      ? ["cpu", "gpu", "psu", "ram", "motherboard", "storage", "case", "cooler"]
      : ["gpu", "cpu", "ram", "storage", "cooler", "psu", "case", "motherboard"];
  for (let pass = 0; pass < 12; pass++) {
    const rem = budget - currentTotal();
    if (rem < budget * 0.03) break;
    let upgraded = false;
    for (const slot of upgradeOrder) {
      if (lockedIds[slot] || !selected[slot]) continue;
      const cur = selected[slot];
      const curScore = scorePartForOptimizer(cur, useCase, variant, aesthetic, quietPrio, futurePrio, aesPrio);
      const cands = [];
      for (const c of catalog[slot] || []) {
        const diff = c.best_price - cur.best_price;
        if (diff <= 0 || diff > rem) continue;
        if (slot === "gpu" && !brandOk(c, gpuBrand)) continue;
        if (slot === "cpu" && (!brandOk(c, cpuBrand) || String(c.specs?.socket || "") !== cpuSock)) continue;
        if (slot === "motherboard" && (String(c.specs?.socket || "") !== cpuSock || String(c.specs?.ddr_type || "") !== moboDdr)) continue;
        if (slot === "ram" && String(c.specs?.ddr_type || "") !== moboDdr) continue;
        const cScore = scorePartForOptimizer(c, useCase, variant, aesthetic, quietPrio, futurePrio, aesPrio);
        if (cScore > curScore * 1.03) cands.push([cScore - curScore, c]);
      }
      cands.sort((a, b) => b[0] - a[0]);
      for (const [, bestC] of cands.slice(0, 6)) {
        const trial = { ...selected, [slot]: bestC };
        if (analyzeCompatibility(trial).error_count === 0) {
          selected[slot] = bestC;
          upgraded = true;
          break;
        }
      }
      if (upgraded) break;
    }
    if (!upgraded) break;
  }

  const totalPrice = currency === "INR" ? Math.round(currentTotal()) : Math.round(currentTotal() * 100) / 100;
  const compat = analyzeCompatibility(selected, usedMode);
  const perf = analyzePerformance(selected, totalPrice, profile.resolution);

  const allocation = ["gpu", "cpu", "motherboard", "ram", "storage", "psu", "case", "cooler", "monitor", "keyboard", "mouse", "headset"]
    .filter((sl) => selected[sl])
    .map((sl) => ({
      slot: sl,
      price: Number(selected[sl].best_price),
      percent: Math.round((Number(selected[sl].best_price) / Math.max(totalPrice, 1)) * 1000) / 10,
      name: selected[sl].name,
    }));

  const labels = {
    balanced: ["Balanced Best-Value", "Optimal FPS-per-currency with clean thermals and zero bottlenecks."],
    max_perf: ["Max Performance", "Pushes maximum budget straight into GPU & CPU raw horsepower."],
    future_proof: ["Future-Proof Platform", "Prioritizes upgradeable socket, DDR5, ATX 3.1 PSU headroom & airflow."],
  };
  const [title, tagline] = labels[variant] || ["Optimized Build", ""];

  const partsPayload = {};
  for (const [sl, p] of Object.entries(selected)) {
    partsPayload[sl] = { part_id: p.id, store_id: p.best_store_id || "", locked: Boolean(lockedIds[sl]) };
  }
  const missingSlots = REQUIRED_PRESET_SLOTS.filter((sl) => !selected[sl]);
  if (!selected.cooler && !catalog.cooler?.length) missingSlots.push("cooler");

  return {
    variant,
    title,
    tagline,
    total_price: totalPrice,
    budget,
    remaining: Math.round((budget - totalPrice) * 100) / 100,
    currency,
    region,
    used_mode: usedMode,
    within_budget: totalPrice <= budget * 1.01,
    partial: missingSlots.length > 0,
    missing_slots: missingSlots,
    parts_payload: partsPayload,
    resolved_parts: selected,
    allocation,
    compatibility: compat,
    performance: perf,
  };
}

function generateBuilds(snap, body) {
  const region = String(body?.region || "IN").toUpperCase();
  const currency = String(body?.currency || REGION_CURRENCY[region] || "INR").toUpperCase();
  const budget = Number(body?.budget || (currency === "INR" ? 120000 : 1400));
  const useCase = String(body?.use_case || "1440p_gaming");
  const priorities = body?.priorities || {};
  const constraints = body?.constraints || {};
  const inStockOnly = constraints.in_stock_only !== false;
  const usedMode = Boolean(constraints.used_mode);

  const neededCats = [...CORE_DESKTOP_SLOTS];
  if (constraints.include_monitor) neededCats.push("monitor");
  if (constraints.include_peripherals) neededCats.push("keyboard", "mouse", "headset");

  const catalog = {};
  for (const cat of neededCats) {
    let items = queryPartsInternal(snap, { category: cat, region, currency, in_stock: inStockOnly, used_mode: usedMode, all_items: true }).items;
    if (!items.length && inStockOnly) {
      items = queryPartsInternal(snap, { category: cat, region, currency, in_stock: false, used_mode: usedMode, all_items: true }).items;
    }
    catalog[cat] = items;
  }

  const missingCategories = CORE_DESKTOP_SLOTS.filter((c) => !catalog[c]?.length);
  const availableCategories = CORE_DESKTOP_SLOTS.filter((c) => catalog[c]?.length > 0);
  const variants = ["balanced", "max_perf", "future_proof"].map((v) =>
    buildSingleVariant(snap, catalog, budget, region, currency, useCase, v, priorities, constraints)
  );

  return {
    budget,
    region,
    currency,
    use_case: useCase,
    use_case_label: (USE_CASE_PROFILES[useCase] || USE_CASE_PROFILES["1440p_gaming"]).label,
    partial_catalog: missingCategories.length > 0,
    missing_categories: missingCategories,
    available_categories: availableCategories,
    variants,
  };
}

function exportMarkdown(buildName, resolvedItems, analysis, currency) {
  const compat = analysis.compatibility || {};
  const power = compat.power || {};
  const perf = analysis.performance || {};
  const cart = analysis.cart?.split || {};
  const lines = [`### ${buildName}`, "", "| Type | Item | Store | Price |", "| :--- | :--- | :--- | ---: |"];
  for (const it of resolvedItems) {
    const label = SLOT_LABELS[it.slot] || it.slot;
    const name = it.part.name;
    const url = it.url || "";
    const cell = url.startsWith("http") ? `[${name}](${url})` : name;
    lines.push(`| **${label}** | ${cell} | ${it.selected_store_name || "—"} | ${formatCurrency(it.effective_price, currency)} |`);
  }
  lines.push(
    `| | | **Total** | **${formatCurrency(cart.total || 0, currency)}** |`,
    "",
    `- **Compatibility**: \`${String(compat.status || "ok").toUpperCase()}\` (${compat.error_count || 0} errors, ${compat.warning_count || 0} warnings)`,
    `- **Estimated Wattage**: \`${power.gaming_load_w || 0}W\` gaming / \`${power.peak_load_w || 0}W\` peak (Rec. \`${power.recommended_psu_w || 0}W\` PSU)`,
    `- **Estimated Avg FPS**: 1080p \`${perf.avg_fps?.["1080p"] || 0}\` · 1440p \`${perf.avg_fps?.["1440p"] || 0}\` · 4K \`${perf.avg_fps?.["4K"] || 0}\``,
    "",
    "*Generated with RigForge PC Building Studio*"
  );
  return lines.join("\n");
}

function exportCsv(resolvedItems, currency) {
  const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const rows = [["Category", "Part Name", "Brand", "Store", "Currency", "Price", "In Stock", "URL"]];
  for (const it of resolvedItems) {
    rows.push([
      SLOT_LABELS[it.slot] || it.slot,
      it.part.name,
      it.part.brand || "",
      it.selected_store_name || "",
      currency,
      Math.round(Number(it.effective_price || 0) * 100) / 100,
      it.in_stock ? "Yes" : "No",
      it.url || "",
    ]);
  }
  return rows.map((r) => r.map(esc).join(",")).join("\n");
}

function listLocalAlerts(snap) {
  const alerts = readStorage(LS_ALERTS, []);
  return alerts.map((al) => {
    const part = getPartById(snap, al.part_id);
    const enr = part ? enrichPartWithOffer(snap, part, al.region || "IN", al.currency || "INR") : null;
    const curPrice = enr?.best_price || 0;
    return {
      ...al,
      part_name: part?.name || al.part_name || al.part_id,
      current_price: curPrice,
      triggered: curPrice > 0 && curPrice <= Number(al.target_price_native || 0),
    };
  });
}

// --- Main Static API Router ---

export async function handleStaticApi(pathWithQuery, method = "GET", body = null) {
  const snap = await ensureStaticSnapshotLoaded();
  const [pathname, queryStr = ""] = String(pathWithQuery || "").split("?");
  const qs = new URLSearchParams(queryStr);
  const qOne = (k, def = "") => qs.get(k) ?? def;

  if (method === "GET") {
    if (pathname === "/api/health") {
      return { status: "ok", service: "rigforge-static", parts: getAllParts(snap).length, last_synced: snap.lastSynced };
    }

    if (pathname === "/api/bootstrap") {
      const reg = qOne("region", "IN").toUpperCase();
      const presetsForRegion = snap.presets?.by_region?.[reg] || snap.presets || snap.bootstrap?.presets;
      const builds = readStorage(LS_BUILDS, []);
      const settings = { ...(snap.bootstrap?.settings || {}), ...readStorage(LS_SETTINGS, {}) };
      const allParts = getAllParts(snap);
      const counts = { ...(snap.bootstrap?.category_counts || {}) };
      for (const cp of readStorage(LS_CUSTOM_PARTS, [])) {
        counts[cp.category] = (counts[cp.category] || 0) + 1;
      }
      return {
        ...snap.bootstrap,
        static_snapshot: true,
        fx_rates: getFxRatesList(snap),
        settings,
        builds,
        presets: presetsForRegion,
        category_counts: counts,
        total_parts: allParts.length,
        alerts: listLocalAlerts(snap),
        last_synced: snap.lastSynced,
      };
    }

    if (pathname === "/api/presets") {
      const reg = qOne("region", "IN").toUpperCase();
      return snap.presets?.by_region?.[reg] || snap.presets || { available: false, presets: [] };
    }

    if (pathname === "/api/parts") {
      const res = queryPartsInternal(snap, {
        category: qOne("category", "all"),
        q: qOne("q", ""),
        region: qOne("region", "IN"),
        currency: qOne("currency", ""),
        in_stock: qOne("in_stock"),
        deals_only: qOne("deals_only"),
        color: qOne("color", "any"),
        brand: qOne("brand", "any"),
        socket: qOne("socket", "any"),
        ddr_type: qOne("ddr_type", "any"),
        form_factor: qOne("form_factor", "any"),
        min_price: qOne("min_price"),
        max_price: qOne("max_price"),
        used_mode: qOne("used_mode"),
        sort: qOne("sort", "value"),
        page: qOne("page", "1"),
        limit: qOne("limit", "60"),
        include_laptops: qOne("include_laptops"),
        compat_parts: qOne("compat_parts"),
      });
      return res;
    }

    const mPart = pathname.match(/^\/api\/parts\/([^/]+)$/);
    if (mPart) {
      const pid = decodeURIComponent(mPart[1]);
      const part = getPartById(snap, pid);
      if (!part) {
        const err = new Error("HTTP 404: Part not found");
        err.status = 404;
        throw err;
      }
      const region = qOne("region", "IN").toUpperCase();
      const offersReg = getOffersForRegion(part, region).map((o) => ({ ...o, last_synced: o.last_checked || snap.lastSynced }));
      const offersAll = (part.offers || []).map((o) => ({ ...o, last_synced: o.last_checked || snap.lastSynced }));
      const bestOff = offersReg[0] || offersAll[0];
      const history =
        Array.isArray(part.history) && part.history.length
          ? part.history
          : bestOff
            ? [{ recorded_at: bestOff.last_checked || snap.lastSynced, price_native: bestOff.price_native }]
            : [];
      const historyStats =
        part.history_stats ||
        (bestOff ? { min: bestOff.price_native, avg: bestOff.price_native, max: bestOff.price_native, latest: bestOff.price_native } : {});
      return {
        part,
        region,
        offers: offersReg,
        all_offers: offersAll,
        store_urls: offersReg.filter((o) => o.url),
        last_synced: bestOff?.last_checked || snap.lastSynced,
        global_last_synced: snap.lastSynced,
        history,
        history_stats: historyStats,
        alerts: listLocalAlerts(snap).filter((a) => a.part_id === pid),
      };
    }

    if (pathname === "/api/builds") {
      return { builds: readStorage(LS_BUILDS, []) };
    }

    const mBuild = pathname.match(/^\/api\/builds\/([^/]+)$/);
    if (mBuild) {
      const bid = decodeURIComponent(mBuild[1]);
      const found = readStorage(LS_BUILDS, []).find((b) => b.id === bid);
      if (!found) {
        const err = new Error("HTTP 404: Build not found");
        err.status = 404;
        throw err;
      }
      return found;
    }

    if (pathname === "/api/stores") {
      return snap.stores || { stores: snap.bootstrap?.stores || [], scrapers: snap.bootstrap?.scrapers || [], last_synced: snap.lastSynced };
    }

    if (pathname === "/api/sync/status") {
      return { ...(snap.bootstrap?.sync_status || {}), running: false, last_synced: snap.lastSynced };
    }

    if (pathname === "/api/alerts") {
      return { alerts: listLocalAlerts(snap) };
    }
  }

  if (method === "POST") {
    if (pathname === "/api/analyze") {
      return runFullAnalysis(snap, body || {});
    }

    if (pathname === "/api/autobuild") {
      return generateBuilds(snap, body || {});
    }

    if (pathname === "/api/builds") {
      const builds = readStorage(LS_BUILDS, []);
      const now = new Date().toISOString();
      const id = body?.id || slugifyId("build", body?.name || "custom");
      const record = {
        id,
        name: String(body?.name || "Custom Build").trim(),
        description: String(body?.description || ""),
        region: String(body?.region || "IN").toUpperCase(),
        budget_native: Number(body?.budget_native || 150000),
        use_case: String(body?.use_case || "1440p_gaming"),
        used_mode: Boolean(body?.used_mode),
        parts: body?.parts || {},
        checklist: body?.checklist || {},
        updated_at: now,
      };
      const idx = builds.findIndex((b) => b.id === id);
      if (idx >= 0) builds[idx] = record;
      else builds.unshift(record);
      writeStorage(LS_BUILDS, builds);
      return record;
    }

    if (pathname === "/api/compare") {
      const builds = readStorage(LS_BUILDS, []);
      const buildIds = body?.build_ids || [];
      const region = String(body?.region || "IN").toUpperCase();
      const currency = String(body?.currency || REGION_CURRENCY[region] || "INR").toUpperCase();
      const resolution = String(body?.resolution || "1440p");
      const compared = [];
      for (const bid of buildIds.slice(0, 4)) {
        const b = builds.find((x) => x.id === bid);
        if (!b) continue;
        const analysis = runFullAnalysis(snap, {
          parts: b.parts,
          region,
          currency,
          resolution,
          used_mode: Boolean(b.used_mode),
        });
        compared.push({ build: b, analysis });
      }
      return { compared, currency, resolution };
    }

    if (pathname === "/api/export") {
      const fmt = String(body?.format || "markdown").toLowerCase();
      const buildName = String(body?.name || "RigForge Custom Build");
      const region = String(body?.region || "IN").toUpperCase();
      const currency = String(body?.currency || REGION_CURRENCY[region] || "INR").toUpperCase();
      const analysis = runFullAnalysis(snap, body || {});
      let content = "";
      if (fmt === "csv") content = exportCsv(analysis.resolved_items, currency);
      else if (fmt === "json") {
        content = JSON.stringify(
          { name: buildName, region, currency, parts: body?.parts || {}, total: analysis.cart.split.total },
          null,
          2
        );
      } else {
        content = exportMarkdown(buildName, analysis.resolved_items, analysis, currency);
      }
      return { format: fmt, content };
    }

    if (pathname === "/api/parts/custom") {
      const name = String(body?.name || "").trim();
      const category = String(body?.category || "gpu").toLowerCase();
      const price = Number(body?.price || 0);
      if (!name || price <= 0) {
        const err = new Error("HTTP 400: Name and positive price are required");
        err.status = 400;
        throw err;
      }
      const region = String(body?.region || "IN").toUpperCase();
      const currency = String(body?.currency || REGION_CURRENCY[region] || "INR").toUpperCase();
      const storeName = String(body?.store_name || "Custom Store").trim() || "Custom Store";
      const pid = slugifyId(category, name);
      const now = new Date().toISOString();
      const part = {
        id: pid,
        category,
        name,
        brand: String(body?.brand || "Custom").trim() || "Custom",
        model_key: `${category}:${pid}`,
        specs: body?.specs || {},
        perf_score: Number(body?.perf_score || 450),
        work_score: Number(body?.work_score || 450),
        tdp_watts: Number(body?.tdp_watts || 0),
        color: String(body?.color || "black"),
        has_rgb: Boolean(body?.has_rgb),
        sff_friendly: false,
        image_url: "",
        release_year: 2025,
        used_multiplier: 0.72,
        source: "manual",
        offers: [
          {
            store_id: slugifyId("custom", storeName),
            store_name: storeName,
            region,
            price_native: price,
            currency,
            mrp_native: 0,
            price_usd: convertPrice(snap, price, currency, "USD"),
            in_stock: true,
            stock_text: "In Stock",
            shipping_native: 0,
            url: String(body?.url || "").trim(),
            sku: "",
            last_checked: now,
          },
        ],
      };
      const custom = readStorage(LS_CUSTOM_PARTS, []);
      custom.unshift(part);
      writeStorage(LS_CUSTOM_PARTS, custom);
      return { part_id: pid, part };
    }

    if (pathname === "/api/alerts") {
      const partId = String(body?.part_id || "").trim();
      const target = Number(body?.target_price || 0);
      if (!partId || target <= 0) {
        const err = new Error("HTTP 400: part_id and positive target_price required");
        err.status = 400;
        throw err;
      }
      const alerts = readStorage(LS_ALERTS, []);
      const part = getPartById(snap, partId);
      const alert = {
        id: Date.now(),
        part_id: partId,
        part_name: part?.name || partId,
        region: String(body?.region || "IN").toUpperCase(),
        target_price_native: target,
        currency: String(body?.currency || "INR").toUpperCase(),
        created_at: new Date().toISOString(),
      };
      alerts.unshift(alert);
      writeStorage(LS_ALERTS, alerts);
      return { alert };
    }

    if (pathname === "/api/settings") {
      const cur = readStorage(LS_SETTINGS, {});
      const next = { ...cur, ...(body || {}) };
      writeStorage(LS_SETTINGS, next);
      return { settings: next };
    }

    if (pathname === "/api/fx/refresh") {
      try {
        const r = await fetch("https://open.er-api.com/v6/latest/USD", { cache: "no-store" });
        const j = await r.json();
        if (j?.rates?.INR) {
          const updated = {
            USD: 1.0,
            INR: Number(j.rates.INR),
            GBP: Number(j.rates.GBP || 0.79),
            EUR: Number(j.rates.EUR || 0.92),
          };
          writeStorage(LS_FX, updated);
          return { status: "ok", source: "open.er-api.com", rates: updated };
        }
      } catch (e) {
        return { status: "fallback", error: String(e?.message || "Network unavailable") };
      }
      return { status: "fallback", error: "Using snapshot FX rates" };
    }

    if (pathname.startsWith("/api/sync/") || pathname === "/api/import-url" || pathname === "/api/stores") {
      const err = new Error(
        "Live store scraping requires the local RigForge engine (RigForge.exe or rigforge.pyz) running on http://127.0.0.1:8765."
      );
      err.status = 503;
      err.requiresLocalEngine = true;
      throw err;
    }
  }

  if (method === "PUT") {
    const mBuild = pathname.match(/^\/api\/builds\/([^/]+)$/);
    if (mBuild) {
      const bid = decodeURIComponent(mBuild[1]);
      return handleStaticApi("/api/builds", "POST", { ...(body || {}), id: bid });
    }
  }

  if (method === "DELETE") {
    const mBuild = pathname.match(/^\/api\/builds\/([^/]+)$/);
    if (mBuild) {
      const bid = decodeURIComponent(mBuild[1]);
      const builds = readStorage(LS_BUILDS, []);
      const next = builds.filter((b) => b.id !== bid);
      writeStorage(LS_BUILDS, next);
      return { deleted: next.length < builds.length };
    }
    const mAlert = pathname.match(/^\/api\/alerts\/(\d+)$/);
    if (mAlert) {
      const aid = Number(mAlert[1]);
      const alerts = readStorage(LS_ALERTS, []);
      const next = alerts.filter((a) => Number(a.id) !== aid);
      writeStorage(LS_ALERTS, next);
      return { deleted: next.length < alerts.length };
    }
  }

  const err = new Error(`HTTP 404: Endpoint ${pathname} not available in static snapshot mode`);
  err.status = 404;
  throw err;
}
