"""Bottleneck analyzer, 10-game FPS estimator, AI/LLM matrix, monitor matcher & upgrade advisor."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from .db import Database
from .spec_parser import (
    infer_missing_specs,
    is_laptop_title,
    is_prebuilt_desktop,
    parse_laptop_specs,
    parse_product,
)


def estimate_part_scores(part: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure any live-scraped part has accurate rule-based gaming/productivity scores, TDP, and MSRP.

    Non-destructively returns an enriched copy with `perf_score`, `work_score`, `tdp_watts`,
    plus explicit `gaming_score`, `productivity_score`, `tdp_w`, and `msrp_usd` fields.
    """
    if not isinstance(part, dict):
        return {}
    enriched = infer_missing_specs(part)
    cat = str(enriched.get("category") or "").lower()
    name = str(enriched.get("name") or "")
    specs = dict(enriched.get("specs") or {})

    perf = float(enriched.get("perf_score") or 0.0)
    work = float(enriched.get("work_score") or 0.0)
    tdp = int(enriched.get("tdp_watts") or specs.get("tdp_watts") or specs.get("tdp_w") or 0)
    msrp_usd = float(specs.get("msrp_usd") or 0.0)

    if cat == "laptop":
        l_specs, l_perf, l_work, l_tdp = parse_laptop_specs(name)
        for k, v in l_specs.items():
            if k not in specs or specs[k] in (None, "", 0, []):
                specs[k] = v
        if perf <= 0:
            perf = l_perf
        if work <= 0:
            work = l_work
        if tdp <= 0:
            tdp = l_tdp
        if msrp_usd <= 0:
            # Conservative reference MSRP estimate for laptops based on tier
            msrp_usd = round(max(450.0, 320.0 + perf * 2.1 + int(specs.get("ram_gb", 16)) * 6.0), 2)
    else:
        if perf <= 0 or work <= 0 or (cat in ("cpu", "gpu") and tdp <= 0) or msrp_usd <= 0:
            parsed = parse_product(
                title=name,
                category_hint=cat,
                vendor=str(enriched.get("brand") or ""),
                source=str(enriched.get("source") or "live_sync"),
            )
            if parsed and (not cat or parsed.get("category") == cat):
                p_specs = parsed.get("specs") or {}
                for k, v in p_specs.items():
                    if k not in specs or specs[k] in (None, "", 0, []):
                        if v not in (None, "", 0, []):
                            specs[k] = v
                if perf <= 0:
                    perf = float(parsed.get("perf_score") or 0.0)
                if work <= 0:
                    work = float(parsed.get("work_score") or 0.0)
                if tdp <= 0:
                    tdp = int(parsed.get("tdp_watts") or p_specs.get("tdp_watts") or 0)
                if msrp_usd <= 0 and p_specs.get("msrp_usd"):
                    msrp_usd = float(p_specs["msrp_usd"])

        # Final deterministic rule-based fallbacks if a brand-new or obscure SKU wasn't in lookup tables
        if cat == "cpu":
            cores = int(specs.get("cores") or 6)
            boost = float(specs.get("boost_ghz") or 4.6)
            if perf <= 0:
                perf = round(min(960.0, max(280.0, 260.0 + cores * 26.0 + boost * 45.0)), 1)
            if work <= 0:
                work = round(min(970.0, max(240.0, 180.0 + cores * 36.0 + boost * 35.0)), 1)
            if tdp <= 0:
                tdp = 125 if cores >= 12 else (105 if cores >= 8 else 65)
            if msrp_usd <= 0:
                msrp_usd = round(max(99.0, 75.0 + cores * 28.0), 2)
        elif cat == "gpu":
            vram = int(specs.get("vram_gb") or 8)
            if perf <= 0:
                perf = round(min(950.0, max(160.0, 140.0 + vram * 34.0)), 1)
            if work <= 0:
                work = round(perf * 0.92, 1)
            if tdp <= 0:
                tdp = 300 if vram >= 16 else (220 if vram >= 12 else 150)
            if msrp_usd <= 0:
                msrp_usd = round(max(179.0, perf * 0.88), 2)
            specs.setdefault("rt_score", round(perf * 0.95, 1))
            specs.setdefault("cuda_ai_score", round(perf * (0.95 if "nvidia" in str(specs.get("vendor_arch", "")) else 0.72), 1))
            specs.setdefault("bandwidth_gbps", max(192, vram * 36))
            specs.setdefault("transient_spike_w", int(round(tdp * 1.55)))
        elif cat == "motherboard":
            if perf <= 0:
                perf = 620.0
            if work <= 0:
                work = perf
            if tdp <= 0:
                tdp = 35
        elif cat == "ram":
            cap = int(specs.get("capacity_gb") or 16)
            spd = int(specs.get("speed_mts") or (6000 if specs.get("ddr_type") == "DDR5" else 3200))
            if perf <= 0:
                perf = round(min(980.0, cap * 9.0 + spd / 20.0), 1)
            if work <= 0:
                work = round(min(990.0, cap * 14.0 + spd / 25.0), 1)
            if tdp <= 0:
                tdp = 5 * int(specs.get("sticks") or 2)
        elif cat == "storage":
            cap = int(specs.get("capacity_gb") or 1000)
            read_mb = int(specs.get("read_mb_s") or 3500)
            if perf <= 0:
                perf = round(min(990.0, read_mb / 14.0 + min(cap, 4000) / 16.0), 1)
            if work <= 0:
                work = round(min(995.0, read_mb / 13.0 + min(cap, 4000) / 12.0), 1)
            if tdp <= 0:
                tdp = 6
        elif cat == "psu":
            watts = int(specs.get("wattage") or 650)
            if perf <= 0:
                perf = round(min(980.0, watts * 0.65 + 100.0), 1)
            if work <= 0:
                work = perf
        elif cat == "case":
            if perf <= 0:
                perf = 720.0
            if work <= 0:
                work = perf
        elif cat == "cooler":
            cap_w = int(specs.get("tdp_capacity_w") or 185)
            if perf <= 0:
                perf = round(min(960.0, cap_w * 2.9), 1)
            if work <= 0:
                work = perf
            if tdp <= 0:
                tdp = 8 if specs.get("type") == "AIO" else 4
        else:
            if perf <= 0:
                perf = 500.0
            if work <= 0:
                work = perf

    if msrp_usd > 0:
        specs["msrp_usd"] = round(msrp_usd, 2)
    if tdp > 0:
        specs["tdp_watts"] = tdp
        specs["tdp_w"] = tdp

    enriched["specs"] = specs
    enriched["perf_score"] = round(perf, 1)
    enriched["work_score"] = round(work, 1)
    enriched["gaming_score"] = round(perf, 1)
    enriched["productivity_score"] = round(work, 1)
    enriched["tdp_watts"] = tdp
    enriched["tdp_w"] = tdp
    if msrp_usd > 0:
        enriched["msrp_usd"] = round(msrp_usd, 2)
    return enriched


def score_laptop(part: Dict[str, Any]) -> Dict[str, Any]:
    """Score a laptop part using its parsed CPU, GPU, RAM, storage, and display refresh rate."""
    copy = dict(part)
    copy["category"] = "laptop"
    return estimate_part_scores(copy)

# (game_name, gpu_weight, cpu_weight, base_1440p_fps_at_perf_600, rt_heavy, note)
GAMES_BENCH = [
    ("Cyberpunk 2077 (Ultra + RT)", 0.88, 0.12, 74, True, "RT Ultra"),
    ("Black Myth: Wukong", 0.86, 0.14, 72, True, "Cinematic"),
    ("Valorant (Comp)", 0.35, 0.65, 420, False, "High FPS"),
    ("Counter-Strike 2", 0.48, 0.52, 265, False, "Medium-High"),
    ("Fortnite (DX12)", 0.60, 0.40, 175, False, "Comp DX12"),
    ("Red Dead Redemption 2", 0.82, 0.18, 104, False, "Ultra"),
    ("Baldur's Gate 3", 0.56, 0.44, 118, False, "Ultra (Act 3)"),
    ("Forza Horizon 5", 0.80, 0.20, 148, False, "Extreme"),
    ("Helldivers 2", 0.72, 0.28, 108, False, "Ultra"),
    ("Elden Ring", 0.76, 0.24, 96, False, "60 FPS Cap In-Game"),
]

RES_MULTIPLIERS = {
    "1080p": {"gpu": 1.48, "cpu": 1.00, "gpu_weight_shift": -0.14},
    "1440p": {"gpu": 1.00, "cpu": 1.00, "gpu_weight_shift": 0.00},
    "4K": {"gpu": 0.54, "cpu": 1.02, "gpu_weight_shift": 0.18},
}


def analyze_performance(
    resolved_parts: Dict[str, Any],
    total_cost_display: float = 0.0,
    resolution: str = "1440p",
    upscaling: str = "off",
    frame_gen: bool = False,
) -> Dict[str, Any]:
    cpu = estimate_part_scores(resolved_parts["cpu"]) if resolved_parts.get("cpu") else None
    gpu = estimate_part_scores(resolved_parts["gpu"]) if resolved_parts.get("gpu") else None
    ram = estimate_part_scores(resolved_parts["ram"]) if resolved_parts.get("ram") else None
    storage = estimate_part_scores(resolved_parts["storage"]) if resolved_parts.get("storage") else None

    if resolution not in RES_MULTIPLIERS:
        resolution = "1440p"

    cpu_perf = float(cpu.get("perf_score", 0)) if cpu else 0.0
    cpu_work = float(cpu.get("work_score", 0)) if cpu else 0.0
    gpu_perf = float(gpu.get("perf_score", 0)) if gpu else 0.0
    gpu_work = float(gpu.get("work_score", 0)) if gpu else 0.0
    gpu_rt = float(gpu["specs"].get("rt_score", gpu_perf)) if gpu else 0.0
    gpu_vram = int(gpu["specs"].get("vram_gb", 0)) if gpu else 0
    gpu_bw = float(gpu["specs"].get("bandwidth_gbps", 300)) if gpu else 0.0
    gpu_arch = str(gpu["specs"].get("vendor_arch", "")) if gpu else ""
    gpu_ai = float(gpu["specs"].get("cuda_ai_score", gpu_perf * 0.7)) if gpu else 0.0

    # Slight RAM modifier (dual-channel & DDR5)
    ram_mult = 1.0
    if ram:
        sticks = int(ram["specs"].get("sticks", 2))
        ddr = str(ram["specs"].get("ddr_type", "DDR4"))
        if sticks == 1:
            ram_mult *= 0.89
        elif ddr == "DDR5":
            ram_mult *= 1.03

    # Upscaling & Frame Generation multipliers
    up_mult = 1.0
    if upscaling == "quality":
        up_mult = 1.32 if "nvidia" in gpu_arch else 1.26
    elif upscaling == "balanced":
        up_mult = 1.48 if "nvidia" in gpu_arch else 1.40

    fg_mult = 1.0
    fg_supported = False
    if frame_gen and gpu:
        if gpu_arch == "nvidia_50":
            fg_mult = 1.75
            fg_supported = True
        elif gpu_arch in ("nvidia_40", "amd_9000", "amd_7000"):
            fg_mult = 1.55
            fg_supported = True
        else:
            fg_mult = 1.25  # FSR 3 fallback
            fg_supported = True

    def calc_fps_for_res(res_key: str) -> List[Dict[str, Any]]:
        if not gpu or not cpu:
            return []
        rm = RES_MULTIPLIERS[res_key]
        res_games = []
        for name, gw_base, cw_base, base_fps, rt_heavy, note in GAMES_BENCH:
            g_score = (gpu_rt * 0.65 + gpu_perf * 0.35) if rt_heavy else gpu_perf
            gpu_cap = (g_score / 600.0) * base_fps * rm["gpu"] * up_mult
            cpu_cap = ((cpu_perf * ram_mult) / 760.0) * base_fps * rm["cpu"] * (1.28 if not rt_heavy else 1.15)
            # Soft bottleneck blend heavily weighted by resolution
            gw = max(0.15, min(0.95, gw_base + rm["gpu_weight_shift"]))
            cw = 1.0 - gw
            raw = min(gpu_cap, cpu_cap) * 0.72 + (gpu_cap * gw + cpu_cap * cw) * 0.28
            fps = raw * fg_mult
            low_1pct = fps * (0.72 if not rt_heavy else 0.76) * (0.94 if (ram and int(ram["specs"].get("sticks", 2)) == 1) else 1.0)
            res_games.append(
                {
                    "game": name,
                    "fps": int(round(max(15, fps))),
                    "low_1pct": int(round(max(10, low_1pct))),
                    "note": note,
                    "rt_heavy": rt_heavy,
                    "capped_60": "Elden Ring" in name,
                }
            )
        return res_games

    games_active = calc_fps_for_res(resolution)
    games_1080p = calc_fps_for_res("1080p")
    games_1440p = calc_fps_for_res("1440p")
    games_4k = calc_fps_for_res("4K")

    def avg_fps(glist: List[Dict[str, Any]]) -> float:
        return round(sum(g["fps"] for g in glist) / len(glist), 1) if glist else 0.0

    avg_1080 = avg_fps(games_1080p)
    avg_1440 = avg_fps(games_1440p)
    avg_4k = avg_fps(games_4k)
    avg_active = avg_fps(games_active)

    # Bottleneck calculation for active resolution
    if cpu and gpu:
        # Compare CPU effective capability vs GPU rendering demand at active resolution
        gpu_demand_factor = 1.18 if resolution == "1080p" else (0.96 if resolution == "1440p" else 0.72)
        cpu_supply = cpu_perf * ram_mult
        gpu_demand = gpu_perf * gpu_demand_factor
        ratio = cpu_supply / max(gpu_demand, 1.0)
        if ratio < 0.86:
            bn_side = "cpu"
            bn_pct = round(min(68.0, (1.0 - ratio) * 78.0), 1)
            bn_text = f"CPU Bottleneck at {resolution}: {cpu['name']} holds back {gpu['name']} in CPU-heavy scenes."
        elif ratio > 1.38:
            bn_side = "gpu"
            bn_pct = round(min(65.0, (ratio - 1.15) * 38.0), 1)
            bn_text = f"GPU-Bound at {resolution}: ideal for AAA visuals — upgrading the GPU yields the biggest FPS jump."
        else:
            bn_side = "balanced"
            bn_pct = round(abs(ratio - 1.05) * 14.0, 1)
            bn_text = f"Well Balanced at {resolution}: CPU and GPU complement each other cleanly."
    else:
        bn_side = "incomplete"
        bn_pct = 0.0
        bn_text = "Select both a CPU and GPU to analyze bottlenecks."

    cost_per_fps = round(total_cost_display / max(avg_active, 1.0), 2) if (total_cost_display > 0 and avg_active > 0) else 0.0

    # Creator & Productivity scores
    cb_single = int(round(cpu_perf * 1.42 + (cpu["specs"].get("boost_ghz", 4.5) * 180 if cpu else 0))) if cpu else 0
    cb_multi = int(round(cpu_work * 36.5)) if cpu else 0
    blender_gpu = int(round(gpu_work * 8.4 * (1.35 if "nvidia" in gpu_arch else 0.85))) if gpu else 0
    ssd_bonus = 1.08 if (storage and "Gen5" in str(storage["specs"].get("interface", ""))) else 1.0
    video_4k = int(round((cpu_work * 0.45 + gpu_work * 0.55) * 1.35 * ssd_bonus)) if (cpu or gpu) else 0

    # Local AI / LLM VRAM Tokens/Sec Estimator (Q4 quantization)
    llm_models = [
        ("Llama 3.1 8B (Q4_K_M)", 6.2),
        ("Qwen 2.5 14B (Q4_K_M)", 10.5),
        ("DeepSeek / Qwen 32B (Q4)", 20.5),
        ("Llama 3.3 70B (Q4_K_M)", 42.0),
    ]
    cuda_bonus = 1.18 if "nvidia" in gpu_arch else (0.86 if "amd" in gpu_arch else 0.78)
    llm_matrix = []
    for m_name, vram_req in llm_models:
        if not gpu:
            llm_matrix.append({"model": m_name, "vram_gb": vram_req, "fit": "No GPU", "tok_s": 0, "status": "error"})
            continue
        if gpu_vram >= vram_req:
            # Memory-bandwidth bound rough formula for Q4 tokens/sec
            model_bytes = vram_req * 0.82
            tok_s = round(min(220, max(12, (gpu_bw / max(model_bytes, 1.0)) * 0.72 * cuda_bonus)), 1)
            llm_matrix.append({"model": m_name, "vram_gb": vram_req, "fit": "Fits in VRAM", "tok_s": tok_s, "status": "ok"})
        elif gpu_vram >= vram_req * 0.60:
            tok_s = round(max(4.5, (gpu_bw / max(vram_req, 1.0)) * 0.20 * cuda_bonus), 1)
            llm_matrix.append({"model": m_name, "vram_gb": vram_req, "fit": "Partial RAM Offload", "tok_s": tok_s, "status": "warning"})
        else:
            llm_matrix.append({"model": m_name, "vram_gb": vram_req, "fit": "CPU Offload (Slow)", "tok_s": round(max(1.2, cpu_work / 220.0), 1), "status": "error"})

    return {
        "resolution": resolution,
        "upscaling": upscaling,
        "frame_gen": frame_gen,
        "fg_supported": fg_supported,
        "bottleneck": {
            "side": bn_side,
            "percent": bn_pct,
            "message": bn_text,
        },
        "avg_fps": {
            "1080p": avg_1080,
            "1440p": avg_1440,
            "4K": avg_4k,
            "active": avg_active,
        },
        "cost_per_fps": cost_per_fps,
        "games": games_active,
        "workloads": {
            "cinebench_single": cb_single,
            "cinebench_multi": cb_multi,
            "blender_gpu": blender_gpu,
            "video_4k_score": video_4k,
            "ai_score": int(round(gpu_ai)),
        },
        "llm_matrix": llm_matrix,
        "tier_rating": (
            "Enthusiast 4K / AI" if gpu_perf >= 800
            else "High-End 1440p / 4K" if gpu_perf >= 600
            else "Sweet-Spot 1440p" if gpu_perf >= 460
            else "Strong 1080p High-FPS" if gpu_perf >= 310
            else "Entry 1080p"
        ),
    }


def recommend_monitors_and_peripherals(
    resolved_parts: Dict[str, Any],
    perf: Dict[str, Any],
    db: Database,
    region: str,
    currency: str,
) -> Dict[str, Any]:
    """Recommend best-matching monitors & peripherals based on estimated FPS."""
    avg_1440 = perf["avg_fps"]["1440p"]
    avg_4k = perf["avg_fps"]["4K"]
    if avg_4k >= 75:
        target_res = "4K"
        reason = f"Your rig averages ~{int(avg_4k)} FPS at 4K — pair it with a 4K 144–240Hz OLED/IPS monitor."
    elif avg_1440 >= 85:
        target_res = "1440p"
        reason = f"Your rig hits ~{int(avg_1440)} FPS at 1440p — a 1440p 180Hz+ IPS/OLED display is the sweet spot."
    else:
        target_res = "1080p"
        reason = "A fast 1080p 144–180Hz IPS display maximizes visual smoothness and value for this GPU."

    monitors_res = db.list_parts_with_offers(
        category="monitor", region=region, currency=currency, in_stock=True, sort="value", limit=50
    )["items"]
    matched_monitors = [
        m for m in monitors_res if target_res in str(m["specs"].get("resolution", ""))
    ][:3]
    if len(matched_monitors) < 3:
        matched_monitors = monitors_res[:3]

    case_color = (resolved_parts.get("case") or {}).get("color", "black")
    kbs = db.list_parts_with_offers(category="keyboard", region=region, currency=currency, in_stock=True, sort="value", limit=12)["items"]
    mice = db.list_parts_with_offers(category="mouse", region=region, currency=currency, in_stock=True, sort="value", limit=12)["items"]
    headsets = db.list_parts_with_offers(category="headset", region=region, currency=currency, in_stock=True, sort="value", limit=12)["items"]

    def pick_theme_match(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not items:
            return None
        same = [i for i in items if i.get("color") == case_color]
        return same[0] if same else items[0]

    return {
        "target_resolution": target_res,
        "reason": reason,
        "monitors": matched_monitors,
        "keyboard": pick_theme_match(kbs),
        "mouse": pick_theme_match(mice),
        "headset": pick_theme_match(headsets),
    }


def generate_upgrade_advisor(
    resolved_parts: Dict[str, Any],
    compat: Dict[str, Any],
    perf: Dict[str, Any],
    db: Database,
    region: str,
    currency: str,
    used_mode: bool = False,
) -> List[Dict[str, Any]]:
    """Suggest high-ROI upgrades across 3 budget tiers."""
    suggestions: List[Dict[str, Any]] = []
    cpu = estimate_part_scores(resolved_parts["cpu"]) if resolved_parts.get("cpu") else None
    gpu = estimate_part_scores(resolved_parts["gpu"]) if resolved_parts.get("gpu") else None
    mobo = estimate_part_scores(resolved_parts["motherboard"]) if resolved_parts.get("motherboard") else None
    ram = estimate_part_scores(resolved_parts["ram"]) if resolved_parts.get("ram") else None
    storage = estimate_part_scores(resolved_parts["storage"]) if resolved_parts.get("storage") else None
    psu = estimate_part_scores(resolved_parts["psu"]) if resolved_parts.get("psu") else None
    psu_w = int(psu["specs"].get("wattage", 0)) if psu else 0

    def _clean_desktop_candidates(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for item in items:
            if str(item.get("category") or "").lower() == "laptop":
                continue
            if is_laptop_title(str(item.get("name") or "")) or is_prebuilt_desktop(str(item.get("name") or "")):
                continue
            if float(item.get("best_price") or 0) <= 0:
                continue
            out.append(estimate_part_scores(item))
        return out

    # 1. GPU upgrade
    if gpu:
        cur_gpu_p = float(gpu.get("perf_score", 0))
        cur_gpu_price = db.get_best_offer(gpu["id"], region)
        cur_cost = db.convert_price(cur_gpu_price["price_native"], cur_gpu_price["currency"], currency) if cur_gpu_price else 0
        if used_mode:
            cur_cost *= float(gpu.get("used_multiplier", 0.68))
        candidates = _clean_desktop_candidates(
            db.list_parts_with_offers(
                category="gpu", region=region, currency=currency, used_mode=used_mode, sort="perf", limit=40
            )["items"]
        )
        better = [c for c in candidates if c["id"] != gpu["id"] and c["perf_score"] >= cur_gpu_p * 1.18]
        better.sort(key=lambda c: c["best_price"])
        if better:
            target = better[0]
            delta = round(target["best_price"] - cur_cost)
            gain = round(((target["perf_score"] / max(cur_gpu_p, 1)) - 1) * 82, 1)
            need_psu = int(target["specs"].get("tdp_watts", 200)) + (int(cpu.get("tdp_watts", 65)) if cpu else 65) + 180 > psu_w and psu_w > 0
            suggestions.append(
                {
                    "slot": "gpu",
                    "tier": "Biggest FPS Jump",
                    "current_name": gpu["name"],
                    "target_part": target,
                    "delta_cost": delta,
                    "currency": currency,
                    "est_gain_pct": gain,
                    "note": f"~+{gain}% raster FPS & {target['specs'].get('vram_gb')}GB VRAM." + (" May also need a PSU upgrade." if need_psu else ""),
                    "requires_psu": need_psu,
                }
            )

    # 2. CPU upgrade (same socket first!)
    if cpu and mobo:
        cur_cpu_p = float(cpu.get("perf_score", 0))
        sock = str(mobo["specs"].get("socket", ""))
        cur_cpu_off = db.get_best_offer(cpu["id"], region)
        cur_cost = db.convert_price(cur_cpu_off["price_native"], cur_cpu_off["currency"], currency) if cur_cpu_off else 0
        if used_mode:
            cur_cost *= float(cpu.get("used_multiplier", 0.74))
        candidates = _clean_desktop_candidates(
            db.list_parts_with_offers(
                category="cpu", region=region, currency=currency, socket=sock or None, used_mode=used_mode, sort="perf", limit=30
            )["items"]
        )
        better = [c for c in candidates if c["id"] != cpu["id"] and c["perf_score"] >= cur_cpu_p * 1.12]
        better.sort(key=lambda c: c["best_price"])
        if better:
            target = better[0]
            delta = round(target["best_price"] - cur_cost)
            gain = round(((target["perf_score"] / max(cur_cpu_p, 1)) - 1) * 55, 1)
            suggestions.append(
                {
                    "slot": "cpu",
                    "tier": f"Drop-in {sock} Upgrade" if sock else "CPU Upgrade",
                    "current_name": cpu["name"],
                    "target_part": target,
                    "delta_cost": delta,
                    "currency": currency,
                    "est_gain_pct": gain,
                    "note": "No motherboard swap needed! Strong boost to 1% lows and esports FPS.",
                    "requires_psu": False,
                }
            )

    # 3. RAM / Storage quality-of-life upgrade
    if ram and int(ram["specs"].get("capacity_gb", 16)) < 32:
        ddr = str(ram["specs"].get("ddr_type", "DDR4"))
        cur_r_off = db.get_best_offer(ram["id"], region)
        cur_cost = db.convert_price(cur_r_off["price_native"], cur_r_off["currency"], currency) if cur_r_off else 0
        candidates = _clean_desktop_candidates(
            db.list_parts_with_offers(
                category="ram", region=region, currency=currency, ddr_type=ddr, used_mode=used_mode, sort="price_asc", limit=30
            )["items"]
        )
        better = [c for c in candidates if int(c["specs"].get("capacity_gb", 0)) >= 32 and int(c["specs"].get("sticks", 2)) == 2]
        if better:
            target = better[0]
            suggestions.append(
                {
                    "slot": "ram",
                    "tier": "Multitasking & Stability",
                    "current_name": ram["name"],
                    "target_part": target,
                    "delta_cost": round(target["best_price"] - cur_cost),
                    "currency": currency,
                    "est_gain_pct": 8.0,
                    "note": f"Step up to 32GB {ddr} for modern AAA games, modding, and heavy browser tabs.",
                    "requires_psu": False,
                }
            )
    elif storage and int(storage["specs"].get("capacity_gb", 0)) <= 1000:
        cur_s_off = db.get_best_offer(storage["id"], region)
        cur_cost = db.convert_price(cur_s_off["price_native"], cur_s_off["currency"], currency) if cur_s_off else 0
        candidates = _clean_desktop_candidates(
            db.list_parts_with_offers(
                category="storage", region=region, currency=currency, used_mode=used_mode, sort="price_asc", limit=30
            )["items"]
        )
        better = [c for c in candidates if int(c["specs"].get("capacity_gb", 0)) >= 2000 and "NVMe" in str(c["specs"].get("interface", ""))]
        if better:
            target = better[0]
            suggestions.append(
                {
                    "slot": "storage",
                    "tier": "Storage Expansion",
                    "current_name": storage["name"],
                    "target_part": target,
                    "delta_cost": round(target["best_price"] - cur_cost),
                    "currency": currency,
                    "est_gain_pct": 0.0,
                    "note": "Double your game library capacity to 2TB fast NVMe Gen4.",
                    "requires_psu": False,
                }
            )

    return suggestions[:3]
