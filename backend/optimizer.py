"""Smart Budget Auto-Builder & Optimizer generating 3 distinct compatible builds."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .benchmarks import analyze_performance, estimate_part_scores
from .compatibility import analyze_compatibility
from .db import Database, REGION_CURRENCY
from .spec_parser import infer_missing_specs, is_laptop_title, is_prebuilt_desktop

CORE_DESKTOP_SLOTS: Tuple[str, ...] = (
    "cpu",
    "gpu",
    "motherboard",
    "ram",
    "storage",
    "psu",
    "case",
    "cooler",
)

REQUIRED_PRESET_SLOTS: Tuple[str, ...] = (
    "cpu",
    "gpu",
    "motherboard",
    "ram",
    "storage",
    "psu",
    "case",
)


def _is_valid_desktop_candidate(part: Dict[str, Any]) -> bool:
    if not isinstance(part, dict):
        return False
    if str(part.get("category") or "").lower() == "laptop":
        return False
    name = str(part.get("name") or "")
    if is_laptop_title(name) or is_prebuilt_desktop(name):
        return False
    if float(part.get("best_price") or 0) <= 0:
        return False
    return True


def _prepare_desktop_part(part: Dict[str, Any]) -> Dict[str, Any]:
    """Infer any missing desktop specs & rule-based scores on a live-scraped part."""
    enriched = estimate_part_scores(infer_missing_specs(part))
    return enriched

USE_CASE_PROFILES: Dict[str, Dict[str, Any]] = {
    "1080p_esports": {
        "label": "1080p Esports & High FPS",
        "splits": {"gpu": 0.34, "cpu": 0.23, "motherboard": 0.12, "ram": 0.08, "storage": 0.07, "psu": 0.07, "case": 0.06, "cooler": 0.03},
        "gpu_weight": 0.55,
        "cpu_weight": 0.45,
        "resolution": "1080p",
    },
    "1440p_gaming": {
        "label": "1440p AAA Gaming",
        "splits": {"gpu": 0.41, "cpu": 0.19, "motherboard": 0.12, "ram": 0.07, "storage": 0.07, "psu": 0.06, "case": 0.05, "cooler": 0.03},
        "gpu_weight": 0.72,
        "cpu_weight": 0.28,
        "resolution": "1440p",
    },
    "4k_gaming": {
        "label": "4K Ultra & Ray Tracing",
        "splits": {"gpu": 0.46, "cpu": 0.17, "motherboard": 0.11, "ram": 0.06, "storage": 0.06, "psu": 0.06, "case": 0.05, "cooler": 0.03},
        "gpu_weight": 0.80,
        "cpu_weight": 0.20,
        "resolution": "4K",
    },
    "ai_llm": {
        "label": "Local AI / LLM / CUDA",
        "splits": {"gpu": 0.48, "cpu": 0.14, "motherboard": 0.10, "ram": 0.10, "storage": 0.06, "psu": 0.06, "case": 0.04, "cooler": 0.02},
        "gpu_weight": 0.82,
        "cpu_weight": 0.18,
        "resolution": "4K",
    },
    "video_3d": {
        "label": "Video Editing & 3D Render",
        "splits": {"gpu": 0.34, "cpu": 0.25, "motherboard": 0.11, "ram": 0.10, "storage": 0.08, "psu": 0.05, "case": 0.04, "cooler": 0.03},
        "gpu_weight": 0.50,
        "cpu_weight": 0.50,
        "resolution": "1440p",
    },
    "silent_workstation": {
        "label": "Quiet Workstation",
        "splits": {"gpu": 0.26, "cpu": 0.28, "motherboard": 0.12, "ram": 0.10, "storage": 0.08, "psu": 0.06, "case": 0.05, "cooler": 0.05},
        "gpu_weight": 0.35,
        "cpu_weight": 0.65,
        "resolution": "1440p",
    },
    "sff_itx": {
        "label": "Compact SFF / Mini-ITX",
        "splits": {"gpu": 0.36, "cpu": 0.17, "motherboard": 0.15, "ram": 0.07, "storage": 0.06, "psu": 0.09, "case": 0.07, "cooler": 0.03},
        "gpu_weight": 0.68,
        "cpu_weight": 0.32,
        "resolution": "1440p",
    },
    "budget_entry": {
        "label": "Max-Value Starter PC",
        "splits": {"gpu": 0.37, "cpu": 0.20, "motherboard": 0.12, "ram": 0.08, "storage": 0.08, "psu": 0.07, "case": 0.06, "cooler": 0.02},
        "gpu_weight": 0.68,
        "cpu_weight": 0.32,
        "resolution": "1080p",
    },
}


def _aesthetic_bonus(part: Dict[str, Any], aesthetic: str) -> float:
    if not aesthetic or aesthetic == "any":
        return 1.0
    col = str(part.get("color", "black")).lower()
    if aesthetic == "white":
        return 1.32 if col == "white" else 0.90
    if aesthetic == "black":
        return 1.18 if col == "black" and not part.get("has_rgb") else 0.96
    if aesthetic == "rgb":
        return 1.24 if part.get("has_rgb") else 0.94
    if aesthetic == "wood":
        return 1.38 if col == "wood" else 1.0
    if aesthetic == "sff":
        return 1.28 if part.get("sff_friendly") else 0.85
    return 1.0


def _score_part(
    part: Dict[str, Any],
    use_case: str,
    variant: str,
    aesthetic: str,
    quiet_prio: float,
    future_prio: float,
    aesthetic_prio: float,
) -> float:
    perf = float(part.get("perf_score", 0))
    work = float(part.get("work_score", 0))
    cat = part["category"]

    if use_case in ("video_3d", "silent_workstation"):
        base = perf * 0.35 + work * 0.65
    elif use_case == "ai_llm" and cat == "gpu":
        vram = float(part["specs"].get("vram_gb", 8))
        ai = float(part["specs"].get("cuda_ai_score", perf * 0.7))
        base = ai * 0.55 + vram * 24.0 + work * 0.20
    elif use_case == "ai_llm" and cat == "ram":
        cap = float(part["specs"].get("capacity_gb", 16))
        base = perf * 0.3 + cap * 14.0
    else:
        base = perf * 0.82 + work * 0.18

    if cat == "cpu" and future_prio > 0.35:
        sock = str(part["specs"].get("socket", ""))
        if sock == "AM5":
            base *= 1.18 if variant == "future_proof" else 1.08
        elif sock == "LGA1851":
            base *= 1.05
        elif sock == "AM4":
            base *= 0.86 if variant == "future_proof" else 0.96

    if cat == "gpu" and use_case == "4k_gaming":
        vram = float(part["specs"].get("vram_gb", 8))
        base += vram * 10

    if cat == "psu":
        tier = str(part["specs"].get("tier", "C"))
        atx3 = part["specs"].get("atx_version", "2.x") in ("3.0", "3.1")
        if tier == "S":
            base *= 1.25
        elif tier == "A":
            base *= 1.15
        if atx3:
            base *= 1.12

    if cat == "cooler":
        noise = float(part["specs"].get("noise_dba", 30))
        base *= 1.0 + (32 - noise) * 0.025 * quiet_prio

    if cat == "case":
        airflow = float(part["specs"].get("airflow_score", 7))
        base *= 1.0 + (airflow - 7) * 0.06

    a_mult = _aesthetic_bonus(part, aesthetic)
    if a_mult != 1.0:
        base *= 1.0 + (a_mult - 1.0) * (0.4 + aesthetic_prio * 0.9)

    return base


def _build_single_variant(
    db: Database,
    catalog: Dict[str, List[Dict[str, Any]]],
    budget: float,
    region: str,
    currency: str,
    use_case: str,
    variant: str,
    priorities: Dict[str, float],
    constraints: Dict[str, Any],
) -> Dict[str, Any]:
    profile = USE_CASE_PROFILES.get(use_case, USE_CASE_PROFILES["1440p_gaming"])
    splits = dict(profile["splits"])

    # Normalize priority sliders (0..100 -> 0..1)
    gpu_cpu_slider = float(priorities.get("gpu_vs_cpu", 60)) / 100.0
    quiet_prio = float(priorities.get("quiet_thermals", 50)) / 100.0
    future_prio = float(priorities.get("future_proof", 55)) / 100.0
    aes_prio = float(priorities.get("aesthetics", 35)) / 100.0

    # Shift GPU/CPU split gently based on slider & variant
    delta_gpu = (gpu_cpu_slider - 0.5) * 0.14
    if variant == "max_perf":
        delta_gpu += 0.05
        future_prio = max(0.15, future_prio - 0.25)
    elif variant == "future_proof":
        delta_gpu -= 0.05
        future_prio = min(1.0, future_prio + 0.35)
        splits["motherboard"] += 0.02
        splits["psu"] += 0.02
        splits["ram"] += 0.01

    splits["gpu"] = max(0.22, min(0.54, splits["gpu"] + delta_gpu))
    splits["cpu"] = max(0.11, min(0.34, splits["cpu"] - delta_gpu * 0.65))
    total_w = sum(splits.values())
    splits = {k: v / total_w for k, v in splits.items()}

    cpu_brand = constraints.get("cpu_brand", "any")
    gpu_brand = constraints.get("gpu_brand", "any")
    aesthetic = constraints.get("aesthetic", "any")
    locked_ids: Dict[str, str] = dict(constraints.get("locked_parts") or {})
    include_monitor = bool(constraints.get("include_monitor", False))
    include_peripherals = bool(constraints.get("include_peripherals", False))
    used_mode = bool(constraints.get("used_mode", False))
    is_sff = use_case == "sff_itx" or aesthetic == "sff"

    # Optional monitor/peripheral reserve
    selected: Dict[str, Dict[str, Any]] = {}
    spent = 0.0

    # Honor locked parts first (strictly excluding laptops & pre-builts)
    for slot, pid in locked_ids.items():
        if not pid or slot == "laptop":
            continue
        found = next((p for p in catalog.get(slot, []) if p["id"] == pid), None)
        if not found:
            # Fetch directly even if out-of-stock filter excluded it
            raw_list = db.list_parts_with_offers(category=slot, region=region, currency=currency, used_mode=used_mode, all_items=True)["items"]
            found = next((p for p in raw_list if p["id"] == pid), None)
        if found and _is_valid_desktop_candidate(found):
            prepared = _prepare_desktop_part(found)
            selected[slot] = prepared
            spent += float(prepared["best_price"])

    core_budget = max(0.0, budget - spent)

    if include_monitor and "monitor" not in selected and catalog.get("monitor"):
        mon_target = min(core_budget * 0.22, max(core_budget * 0.14, 12000 if currency == "INR" else 140))
        mon_cands = [m for m in catalog["monitor"] if m["best_price"] <= mon_target * 1.15]
        if not mon_cands:
            mon_cands = sorted(catalog["monitor"], key=lambda x: x["best_price"])[:3]
        if mon_cands:
            mon_cands.sort(key=lambda m: m["perf_score"] / max(m["best_price"], 1) * (1.1 if m["best_price"] <= mon_target else 0.9), reverse=True)
            selected["monitor"] = mon_cands[0]
            core_budget = max(0.0, core_budget - selected["monitor"]["best_price"])

    if include_peripherals:
        for p_cat, p_frac in (("keyboard", 0.04), ("mouse", 0.03), ("headset", 0.03)):
            if p_cat in selected or not catalog.get(p_cat):
                continue
            p_lim = core_budget * p_frac * 1.4
            cands = sorted(catalog[p_cat], key=lambda x: x["best_price"])
            if not cands:
                continue
            fit = [x for x in cands if x["best_price"] <= p_lim]
            pick = max(fit, key=lambda x: x["perf_score"]) if fit else cands[0]
            selected[p_cat] = pick
            core_budget = max(0.0, core_budget - pick["best_price"])

    # Adjust remaining core budget for non-locked core slots that actually have live candidates
    core_slots = list(CORE_DESKTOP_SLOTS)
    rem_slots = [s for s in core_slots if s not in selected and catalog.get(s)]
    if rem_slots:
        rem_w = sum(splits[s] for s in rem_slots)
        targets = {s: max(0.0, core_budget * (splits[s] / rem_w)) for s in rem_slots}
    else:
        targets = {}

    def brand_ok(part: Dict[str, Any], wanted: str) -> bool:
        if not wanted or wanted == "any":
            return True
        b = str(part.get("brand", "")).lower()
        name = str(part.get("name", "")).lower()
        w = wanted.lower()
        if w == "nvidia":
            return "rtx" in name or "geforce" in name or b == "nvidia"
        if w == "amd":
            return "radeon" in name or "rx " in name or "ryzen" in name or b == "amd"
        if w == "intel":
            return "intel" in name or "arc " in name or b == "intel"
        return b == w

    def pick_best(slot: str, candidates: List[Dict[str, Any]], max_price: float, prefer_high_perf: bool = True) -> Optional[Dict[str, Any]]:
        if not candidates:
            return None
        under = [c for c in candidates if c["best_price"] <= max_price * 1.05]
        pool = under if under else sorted(candidates, key=lambda x: x["best_price"])[:4]
        def key_fn(p: Dict[str, Any]) -> float:
            s = _score_part(p, use_case, variant, aesthetic, quiet_prio, future_prio, aes_prio)
            if prefer_high_perf:
                return s
            return s / max(p["best_price"] ** 0.25, 1.0)
        return max(pool, key=key_fn)

    # Determine locked socket/ddr constraints if user locked CPU or Mobo or RAM
    locked_sock = None
    locked_ddr = None
    if "motherboard" in selected:
        locked_sock = str(selected["motherboard"]["specs"].get("socket", ""))
        locked_ddr = str(selected["motherboard"]["specs"].get("ddr_type", ""))
    elif "cpu" in selected:
        locked_sock = str(selected["cpu"]["specs"].get("socket", ""))
    if "ram" in selected and not locked_ddr:
        locked_ddr = str(selected["ram"]["specs"].get("ddr_type", ""))

    # 1. Pick CPU
    if "cpu" not in selected and catalog.get("cpu"):
        cands = [c for c in catalog["cpu"] if brand_ok(c, cpu_brand)]
        if not cands:
            cands = list(catalog["cpu"])
        if locked_sock:
            sc = [c for c in cands if str(c["specs"].get("socket", "")) == locked_sock]
            if sc:
                cands = sc
        if locked_ddr:
            dc = [c for c in cands if locked_ddr in [str(x) for x in c["specs"].get("ddr_support", [])]]
            if dc:
                cands = dc
        # Ensure we have compatible motherboards in catalog for this CPU socket
        avail_mobo_socks = {str(m["specs"].get("socket", "")) for m in catalog.get("motherboard", []) if m["specs"].get("socket")}
        if avail_mobo_socks:
            cands = [c for c in cands if str(c["specs"].get("socket", "")) in avail_mobo_socks] or cands
        if is_sff and catalog.get("motherboard"):
            itx_socks = {str(m["specs"].get("socket", "")) for m in catalog["motherboard"] if m["specs"].get("form_factor") == "ITX"}
            sff_c = [c for c in cands if str(c["specs"].get("socket", "")) in itx_socks]
            if sff_c:
                cands = sff_c
        picked = pick_best("cpu", cands, targets.get("cpu", core_budget * 0.2), prefer_high_perf=True)
        if picked is not None:
            selected["cpu"] = picked

    cpu = selected.get("cpu")
    cpu_sock = str(cpu["specs"].get("socket", "")) if cpu else (locked_sock or "")

    # 2. Pick GPU
    if "gpu" not in selected and catalog.get("gpu"):
        cands = [g for g in catalog["gpu"] if brand_ok(g, gpu_brand)]
        if not cands:
            cands = list(catalog["gpu"])
        if is_sff:
            sc = [g for g in cands if int(g["specs"].get("length_mm", 350)) <= 325]
            if sc:
                cands = sc
        picked = pick_best("gpu", cands, targets.get("gpu", core_budget * 0.4), prefer_high_perf=True)
        if picked is not None:
            selected["gpu"] = picked

    gpu = selected.get("gpu")

    # 3. Pick Motherboard matching CPU socket & RAM/Case constraints
    if "motherboard" not in selected and catalog.get("motherboard"):
        cands = (
            [m for m in catalog["motherboard"] if str(m["specs"].get("socket", "")) == cpu_sock]
            if cpu_sock
            else list(catalog["motherboard"])
        )
        if locked_ddr:
            dc = [m for m in cands if str(m["specs"].get("ddr_type", "")) == locked_ddr]
            if dc:
                cands = dc
        if is_sff:
            ic = [m for m in cands if m["specs"].get("form_factor") == "ITX"]
            if ic:
                cands = ic
        if "case" in selected:
            case_ffs = [str(x) for x in selected["case"]["specs"].get("form_factors", [])]
            cc = [m for m in cands if str(m["specs"].get("form_factor", "")) in case_ffs]
            if cc:
                cands = cc
        if not cands:
            cands = list(catalog["motherboard"])
        picked = pick_best("motherboard", cands, targets.get("motherboard", core_budget * 0.12), prefer_high_perf=(variant == "future_proof"))
        if picked is not None:
            selected["motherboard"] = picked

    mobo = selected.get("motherboard")
    mobo_ddr = str(mobo["specs"].get("ddr_type", "")) if mobo else (locked_ddr or "")
    if not mobo_ddr and cpu:
        ddr_sup = [str(x) for x in cpu["specs"].get("ddr_support", [])]
        mobo_ddr = ddr_sup[0] if ddr_sup else ""
    mobo_ff = str(mobo["specs"].get("form_factor", "ATX")) if mobo else "ATX"
    mobo_ram_slots = int(mobo["specs"].get("ram_slots", 4)) if mobo else 4

    # 4. Pick RAM matching motherboard DDR & slots
    if "ram" not in selected and catalog.get("ram"):
        cands = [
            r for r in catalog["ram"]
            if (not mobo_ddr or str(r["specs"].get("ddr_type", "")) == mobo_ddr)
            and int(r["specs"].get("sticks", 2)) <= mobo_ram_slots
        ]
        if not cands:
            cands = list(catalog["ram"])
        # Prefer dual-channel
        dc = [r for r in cands if int(r["specs"].get("sticks", 2)) == 2]
        if dc:
            cands = dc
        if use_case in ("ai_llm", "video_3d") or variant == "future_proof":
            c32 = [r for r in cands if int(r["specs"].get("capacity_gb", 16)) >= 32]
            if c32 and min(x["best_price"] for x in c32) <= targets.get("ram", 999999) * 1.45:
                cands = c32
        picked = pick_best("ram", cands, targets.get("ram", core_budget * 0.08), prefer_high_perf=True)
        if picked is not None:
            selected["ram"] = picked

    # 5. Pick Storage (NVMe preferred)
    if "storage" not in selected and catalog.get("storage"):
        cands = [s for s in catalog["storage"] if "NVMe" in str(s["specs"].get("interface", ""))]
        if not cands:
            cands = list(catalog["storage"])
        picked = pick_best("storage", cands, targets.get("storage", core_budget * 0.07), prefer_high_perf=True)
        if picked is not None:
            selected["storage"] = picked

    # 6. Pick Case fitting motherboard form factor & GPU length
    gpu_len = int(gpu["specs"].get("length_mm", 250)) if gpu else 0
    if "case" not in selected and catalog.get("case"):
        cands = [
            c for c in catalog["case"]
            if (not mobo_ff or mobo_ff in [str(x) for x in c["specs"].get("form_factors", ["ATX", "mATX", "ITX"])])
            and int(c["specs"].get("max_gpu_mm", 350)) >= gpu_len
        ]
        if is_sff:
            sc = [c for c in cands if c.get("sff_friendly")]
            if sc:
                cands = sc
        if not cands:
            cands = [c for c in catalog["case"] if mobo_ff in [str(x) for x in c["specs"].get("form_factors", [])]] or list(catalog["case"])
        picked = pick_best("case", cands, targets.get("case", core_budget * 0.06), prefer_high_perf=(variant == "future_proof"))
        if picked is not None:
            selected["case"] = picked

    case = selected.get("case")
    case_max_cooler = int(case["specs"].get("max_cooler_mm", 165)) if case else 165
    case_rads = [str(x) for x in case["specs"].get("rad_support", [])] if case else ["240", "360"]
    case_psu_ff = str(case["specs"].get("psu_form_factor", "ATX")) if case else "ATX"

    # 7. Pick Cooler meeting CPU TDP & Case height/radiator clearance
    if "cooler" not in selected and catalog.get("cooler"):
        cpu_max_w = int(cpu["specs"].get("max_power_w", cpu.get("tdp_watts", 90))) if cpu else 90
        cands = []
        for cl in catalog["cooler"]:
            c_socks = [str(s) for s in cl["specs"].get("sockets", [])]
            if cpu_sock and c_socks and cpu_sock not in c_socks:
                continue
            if int(cl["specs"].get("tdp_capacity_w", 150)) < cpu_max_w:
                continue
            if cl["specs"].get("type") == "Air" and int(cl["specs"].get("height_mm", 0)) > case_max_cooler:
                continue
            if cl["specs"].get("type") == "AIO" and str(cl["specs"].get("rad_size_mm", 0)) not in case_rads:
                continue
            cands.append(cl)
        if not cands:
            # Relax TDP requirement slightly, keep physical fit
            cands = [
                cl for cl in catalog["cooler"]
                if (cl["specs"].get("type") == "Air" and int(cl["specs"].get("height_mm", 0)) <= case_max_cooler)
                or (cl["specs"].get("type") == "AIO" and str(cl["specs"].get("rad_size_mm", 0)) in case_rads)
            ] or list(catalog["cooler"])
        if cands:
            # If budget is very tight and CPU includes stock cooler, skip aftermarket cooler
            inc_cooler = bool(cpu["specs"].get("included_cooler", False)) if cpu else False
            est_so_far = sum(float(v["best_price"]) for v in selected.values() if v)
            if not (inc_cooler and est_so_far + min(c["best_price"] for c in cands) > budget * 0.99 and variant != "future_proof"):
                picked = pick_best("cooler", cands, targets.get("cooler", core_budget * 0.04), prefer_high_perf=(quiet_prio > 0.6 or cpu_max_w >= 160))
                if picked is not None:
                    selected["cooler"] = picked

    # 8. Pick PSU meeting wattage & Case SFX/ATX requirement
    if "psu" not in selected and catalog.get("psu"):
        tmp_compat = analyze_compatibility(selected)
        rec_w = int(tmp_compat["power"]["recommended_psu_w"])
        gpu_tdp = int(gpu.get("tdp_watts", 0)) if gpu else 0
        cands = [
            p for p in catalog["psu"]
            if int(p["specs"].get("wattage", 0)) >= rec_w
            and (case_psu_ff != "SFX" or p["specs"].get("form_factor") in ("SFX", "SFX-L"))
        ]
        if not cands:
            # Fallback to highest wattage matching form factor
            ff_match = [p for p in catalog["psu"] if case_psu_ff != "SFX" or p["specs"].get("form_factor") in ("SFX", "SFX-L")]
            cands = sorted(ff_match or catalog["psu"], key=lambda x: -int(x["specs"].get("wattage", 0)))[:3]
        if gpu_tdp >= 220:
            good_tier = [p for p in cands if p["specs"].get("tier") in ("S", "A", "B")]
            if good_tier:
                cands = good_tier
        if variant == "future_proof":
            atx3 = [p for p in cands if p["specs"].get("atx_version") in ("3.0", "3.1")]
            if atx3:
                cands = atx3
        if cands:
            picked = pick_best("psu", cands, max(targets.get("psu", core_budget * 0.07), min(c["best_price"] for c in cands)), prefer_high_perf=(variant == "future_proof"))
            if picked is not None:
                selected["psu"] = picked

    # Iterative Budget Refinement Pass (strictly respect budget while maximizing value)
    def current_total() -> float:
        return sum(float(v["best_price"]) for v in selected.values() if v)

    # Step A: If over budget, step down non-locked components carefully
    downgrade_order = ["cooler", "case", "storage", "motherboard", "ram", "cpu", "gpu", "psu"]
    for _ in range(18):
        tot = current_total()
        if tot <= budget * 1.005:
            break
        improved = False
        for slot in downgrade_order:
            if slot in locked_ids or slot not in selected:
                continue
            cur = selected[slot]
            cheaper = [c for c in catalog.get(slot, []) if c["best_price"] < cur["best_price"] * 0.96]
            if slot == "gpu":
                cheaper = [c for c in cheaper if brand_ok(c, gpu_brand)]
            if slot == "cpu":
                cheaper = [c for c in cheaper if brand_ok(c, cpu_brand) and str(c["specs"].get("socket", "")) == cpu_sock]
            if slot == "motherboard":
                cheaper = [c for c in cheaper if str(c["specs"].get("socket", "")) == cpu_sock and str(c["specs"].get("ddr_type", "")) == mobo_ddr]
            if slot == "ram":
                cheaper = [c for c in cheaper if str(c["specs"].get("ddr_type", "")) == mobo_ddr]
            if slot == "case":
                cheaper = [c for c in cheaper if mobo_ff in [str(x) for x in c["specs"].get("form_factors", [])]]
            cheaper.sort(key=lambda x: -x["best_price"])
            for cand in cheaper[:8]:
                trial = dict(selected)
                trial[slot] = cand
                comp = analyze_compatibility(trial)
                if comp["error_count"] == 0:
                    selected = trial
                    improved = True
                    break
            if improved and current_total() <= budget * 1.005:
                break
        if not improved:
            break

    # Step B: If under budget by >4%, greedily upgrade highest-impact slot
    upgrade_order = ["gpu", "cpu", "ram", "storage", "cooler", "psu", "case", "motherboard"]
    if variant == "future_proof":
        upgrade_order = ["cpu", "gpu", "psu", "ram", "motherboard", "storage", "case", "cooler"]

    for _ in range(12):
        rem = budget - current_total()
        if rem < budget * 0.03:
            break
        upgraded = False
        for slot in upgrade_order:
            if slot in locked_ids or slot not in selected:
                continue
            cur = selected[slot]
            cur_score = _score_part(cur, use_case, variant, aesthetic, quiet_prio, future_prio, aes_prio)
            cands = []
            for c in catalog.get(slot, []):
                diff = c["best_price"] - cur["best_price"]
                if diff <= 0 or diff > rem:
                    continue
                if slot == "gpu" and not brand_ok(c, gpu_brand):
                    continue
                if slot == "cpu" and (not brand_ok(c, cpu_brand) or str(c["specs"].get("socket", "")) != cpu_sock):
                    continue
                if slot == "motherboard" and (str(c["specs"].get("socket", "")) != cpu_sock or str(c["specs"].get("ddr_type", "")) != mobo_ddr):
                    continue
                if slot == "ram" and str(c["specs"].get("ddr_type", "")) != mobo_ddr:
                    continue
                c_score = _score_part(c, use_case, variant, aesthetic, quiet_prio, future_prio, aes_prio)
                if c_score > cur_score * 1.03:
                    cands.append((c_score - cur_score, c))
            cands.sort(key=lambda x: -x[0])
            for _, best_c in cands[:6]:
                trial = dict(selected)
                trial[slot] = best_c
                comp = analyze_compatibility(trial)
                if comp["error_count"] == 0:
                    selected = trial
                    upgraded = True
                    break
            if upgraded:
                break
        if not upgraded:
            break

    total_price = round(current_total(), 2) if currency != "INR" else float(round(current_total()))
    compat = analyze_compatibility(selected, used_mode=used_mode)
    perf = analyze_performance(selected, total_cost_display=total_price, resolution=profile["resolution"])

    allocation = []
    for sl in ["gpu", "cpu", "motherboard", "ram", "storage", "psu", "case", "cooler", "monitor", "keyboard", "mouse", "headset"]:
        if sl in selected:
            pr = float(selected[sl]["best_price"])
            allocation.append(
                {
                    "slot": sl,
                    "price": pr,
                    "percent": round((pr / max(total_price, 1.0)) * 100, 1),
                    "name": selected[sl]["name"],
                }
            )

    variant_labels = {
        "balanced": ("Balanced Best-Value", "Optimal FPS-per-currency with clean thermals and zero bottlenecks."),
        "max_perf": ("Max Performance", "Pushes maximum budget straight into GPU & CPU raw horsepower."),
        "future_proof": ("Future-Proof Platform", "Prioritizes upgradeable socket, DDR5, ATX 3.1 PSU headroom & airflow."),
    }
    title, tagline = variant_labels.get(variant, ("Optimized Build", ""))

    parts_payload = {
        sl: {"part_id": p["id"], "store_id": p.get("best_store_id", ""), "locked": sl in locked_ids}
        for sl, p in selected.items()
        if p
    }
    missing_slots = [sl for sl in REQUIRED_PRESET_SLOTS if sl not in selected]
    if "cooler" not in selected and not catalog.get("cooler"):
        missing_slots.append("cooler")

    return {
        "variant": variant,
        "title": title,
        "tagline": tagline,
        "total_price": total_price,
        "budget": budget,
        "remaining": round(budget - total_price, 2),
        "currency": currency,
        "region": region,
        "used_mode": used_mode,
        "within_budget": total_price <= budget * 1.01,
        "partial": bool(missing_slots),
        "missing_slots": missing_slots,
        "parts_payload": parts_payload,
        "resolved_parts": selected,
        "allocation": allocation,
        "compatibility": compat,
        "performance": perf,
    }


def generate_builds(
    db: Database,
    budget_native: float,
    region: str = "IN",
    currency: str = "INR",
    use_case: str = "1440p_gaming",
    priorities: Optional[Dict[str, float]] = None,
    constraints: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate 3 distinct optimized builds (Balanced, Max Performance, Future-Proof)."""
    priorities = priorities or {}
    constraints = constraints or {}
    in_stock_only = bool(constraints.get("in_stock_only", True))
    used_mode = bool(constraints.get("used_mode", False))

    catalog: Dict[str, List[Dict[str, Any]]] = {}
    needed_cats = list(CORE_DESKTOP_SLOTS)
    if constraints.get("include_monitor"):
        needed_cats.append("monitor")
    if constraints.get("include_peripherals"):
        needed_cats.extend(["keyboard", "mouse", "headset"])

    for cat in needed_cats:
        res = db.list_parts_with_offers(
            category=cat,
            region=region,
            currency=currency,
            in_stock=in_stock_only,
            used_mode=used_mode,
            all_items=True,
        )["items"]
        if not res and in_stock_only:
            res = db.list_parts_with_offers(
                category=cat, region=region, currency=currency, in_stock=False, used_mode=used_mode, all_items=True
            )["items"]
        # Strictly exclude laptops & pre-built desktops, and infer missing specs/scores
        catalog[cat] = [_prepare_desktop_part(p) for p in res if _is_valid_desktop_candidate(p)]

    missing_categories = [c for c in CORE_DESKTOP_SLOTS if not catalog.get(c)]
    available_categories = [c for c in CORE_DESKTOP_SLOTS if catalog.get(c)]

    variants = []
    for v in ("balanced", "max_perf", "future_proof"):
        variants.append(
            _build_single_variant(
                db=db,
                catalog=catalog,
                budget=float(budget_native),
                region=region,
                currency=currency,
                use_case=use_case,
                variant=v,
                priorities=priorities,
                constraints=constraints,
            )
        )

    return {
        "budget": budget_native,
        "region": region,
        "currency": currency,
        "use_case": use_case,
        "use_case_label": USE_CASE_PROFILES.get(use_case, USE_CASE_PROFILES["1440p_gaming"])["label"],
        "partial_catalog": bool(missing_categories),
        "missing_categories": missing_categories,
        "available_categories": available_categories,
        "variants": variants,
    }


def generate_dynamic_presets(
    db: Database,
    region: str = "IN",
    currency: Optional[str] = None,
    used_mode: bool = False,
) -> Dict[str, Any]:
    """Build dynamic preset / showcase builds purely from live-synced parts in `rigforge.db`.

    Never references hard-coded seed part IDs; cleanly returns `available: False` with
    `"Sync stores to populate presets"` when required desktop categories are empty.
    """
    reg = str(region or "IN").upper()
    curr = str(currency or REGION_CURRENCY.get(reg, "INR")).upper()

    # Check live-priced desktop inventory across required categories
    catalog: Dict[str, List[Dict[str, Any]]] = {}
    for cat in CORE_DESKTOP_SLOTS:
        res = db.list_parts_with_offers(
            category=cat,
            region=reg,
            currency=curr,
            in_stock=True,
            used_mode=used_mode,
            all_items=True,
        )["items"]
        if not res:
            res = db.list_parts_with_offers(
                category=cat,
                region=reg,
                currency=curr,
                in_stock=False,
                used_mode=used_mode,
                all_items=True,
            )["items"]
        catalog[cat] = [_prepare_desktop_part(p) for p in res if _is_valid_desktop_candidate(p)]

    missing_required = [cat for cat in REQUIRED_PRESET_SLOTS if not catalog.get(cat)]
    if missing_required:
        return {
            "available": False,
            "message": "Sync stores to populate presets",
            "missing_categories": missing_required,
            "region": reg,
            "currency": curr,
            "presets": [],
        }

    # Tier definitions anchored in USD and converted cleanly to regional currency
    tier_specs = [
        ("preset-esports-1080p", "1080p Esports Value", "Best-value live rig for high-FPS 1080p competitive play", "1080p_esports", 900.0, "balanced"),
        ("preset-gaming-1440p", "1440p Sweet-Spot Gaming", "Balanced live-priced 1440p AAA & competitive build", "1440p_gaming", 1550.0, "balanced"),
        ("preset-creator-work", "Creator & 3D Workstation", "Multi-core CPU + GPU workstation from live listings", "video_3d", 1900.0, "future_proof"),
        ("preset-4k-ai-flagship", "4K Ultra & Local AI", "High-VRAM enthusiast rig built from live flagship stock", "4k_gaming", 2900.0, "max_perf"),
    ]

    presets: List[Dict[str, Any]] = []
    seen_sigs = set()
    for pid, title, desc, use_case, usd_budget, variant_key in tier_specs:
        raw_budget = db.convert_price(usd_budget, "USD", curr)
        if curr == "INR":
            tier_budget = float(round(raw_budget / 5000.0) * 5000.0)
        else:
            tier_budget = float(round(raw_budget / 50.0) * 50.0)
        built = _build_single_variant(
            db=db,
            catalog=catalog,
            budget=tier_budget,
            region=reg,
            currency=curr,
            use_case=use_case,
            variant=variant_key,
            priorities={},
            constraints={"used_mode": used_mode},
        )
        parts_payload = built.get("parts_payload") or {}
        if not parts_payload:
            continue
        sig = tuple(sorted((k, v.get("part_id", "")) for k, v in parts_payload.items()))
        if sig in seen_sigs and len(presets) >= 1:
            continue
        seen_sigs.add(sig)
        resolved = built.get("resolved_parts") or {}
        perf = built.get("performance") or {}
        compat = built.get("compatibility") or {}
        presets.append(
            {
                "id": pid,
                "name": title,
                "description": desc,
                "use_case": use_case,
                "region": reg,
                "currency": curr,
                "budget_native": tier_budget,
                "total_price": built["total_price"],
                "parts": parts_payload,
                "summary": {
                    "cpu": (resolved.get("cpu") or {}).get("name", ""),
                    "gpu": (resolved.get("gpu") or {}).get("name", ""),
                    "ram": (resolved.get("ram") or {}).get("name", ""),
                    "storage": (resolved.get("storage") or {}).get("name", ""),
                },
                "avg_fps": perf.get("avg_fps") or {},
                "resolution": perf.get("resolution") or "1440p",
                "tier_rating": perf.get("tier_rating") or "",
                "error_count": compat.get("error_count", 0),
                "dynamic": True,
            }
        )

    if not presets:
        return {
            "available": False,
            "message": "Sync stores to populate presets",
            "missing_categories": list(REQUIRED_PRESET_SLOTS),
            "region": reg,
            "currency": curr,
            "presets": [],
        }

    return {
        "available": True,
        "message": "",
        "missing_categories": [],
        "region": reg,
        "currency": curr,
        "presets": presets,
    }
