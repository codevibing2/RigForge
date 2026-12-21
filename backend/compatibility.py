"""Deep compatibility, physical clearance, PSU transient wattage, thermal & aesthetic engine."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from .spec_parser import infer_missing_specs


def _round_psu_wattage(watts: float) -> int:
    tiers = [450, 500, 550, 600, 650, 750, 850, 1000, 1200, 1300, 1600]
    for t in tiers:
        if t >= watts:
            return t
    return 1600


def analyze_compatibility(
    resolved_parts: Dict[str, Any], used_mode: bool = False
) -> Dict[str, Any]:
    """Analyze compatibility across all selected build slots.

    `resolved_parts` maps slot -> part dict (with `specs`, `color`, `has_rgb`, etc.),
    and optionally `extra_storage` -> list of part dicts.
    """
    cpu = infer_missing_specs(resolved_parts["cpu"]) if resolved_parts.get("cpu") else None
    gpu = infer_missing_specs(resolved_parts["gpu"]) if resolved_parts.get("gpu") else None
    mobo = infer_missing_specs(resolved_parts["motherboard"]) if resolved_parts.get("motherboard") else None
    ram = infer_missing_specs(resolved_parts["ram"]) if resolved_parts.get("ram") else None
    storage = infer_missing_specs(resolved_parts["storage"]) if resolved_parts.get("storage") else None
    extra_storage = [infer_missing_specs(s) for s in (resolved_parts.get("extra_storage") or []) if s]
    psu = infer_missing_specs(resolved_parts["psu"]) if resolved_parts.get("psu") else None
    case = infer_missing_specs(resolved_parts["case"]) if resolved_parts.get("case") else None
    cooler = infer_missing_specs(resolved_parts["cooler"]) if resolved_parts.get("cooler") else None

    issues: List[Dict[str, Any]] = []

    def add_issue(severity: str, category: str, title: str, detail: str, slots: List[str]):
        issues.append(
            {
                "severity": severity,  # "error" | "warning" | "info"
                "category": category,
                "title": title,
                "detail": detail,
                "affected_slots": slots,
            }
        )

    # 1. CPU <-> Motherboard socket & BIOS
    if cpu and mobo:
        cpu_sock = str(cpu["specs"].get("socket", ""))
        mobo_sock = str(mobo["specs"].get("socket", ""))
        if cpu_sock and mobo_sock and cpu_sock != mobo_sock:
            add_issue(
                "error",
                "Socket",
                f"Socket Mismatch: {cpu_sock} vs {mobo_sock}",
                f"{cpu['name']} uses socket {cpu_sock}, which does not fit {mobo['name']} ({mobo_sock}).",
                ["cpu", "motherboard"],
            )
        else:
            bios_note = str(cpu["specs"].get("bios_note", ""))
            chipset = str(mobo["specs"].get("chipset", ""))
            has_flashback = bool(mobo["specs"].get("bios_flashback", False))
            if bios_note and (
                ("9000" in bios_note and chipset in ("B650", "B650E", "X670", "X670E", "A620"))
                or ("0x12B" in bios_note and chipset in ("B760", "Z790", "H610", "B660"))
            ):
                fb_txt = "This board includes BIOS Flashback for easy USB updating." if has_flashback else "Confirm the board ships with an updated BIOS or borrow a supported CPU to flash."
                add_issue(
                    "warning",
                    "BIOS",
                    f"BIOS Update Check ({chipset})",
                    f"{bios_note} {fb_txt}",
                    ["cpu", "motherboard"],
                )

        # VRM pairing check for high-wattage CPUs
        cpu_max_w = int(cpu["specs"].get("max_power_w", cpu.get("tdp_watts", 65)))
        vrm_tier = str(mobo["specs"].get("vrm_tier", "B"))
        if cpu_max_w >= 200 and vrm_tier == "C":
            add_issue(
                "warning",
                "VRM",
                "Entry-Level VRM with High-Power CPU",
                f"{cpu['name']} can pull up to {cpu_max_w}W, which may thermally throttle on {mobo['name']} ({vrm_tier}-tier VRM).",
                ["cpu", "motherboard"],
            )

    # 2. Motherboard <-> RAM DDR type & slot count
    if mobo and ram:
        mobo_ddr = str(mobo["specs"].get("ddr_type", ""))
        ram_ddr = str(ram["specs"].get("ddr_type", ""))
        if mobo_ddr and ram_ddr and mobo_ddr != ram_ddr:
            add_issue(
                "error",
                "Memory",
                f"RAM Type Mismatch: {ram_ddr} on {mobo_ddr} Board",
                f"{mobo['name']} requires {mobo_ddr} memory, but {ram['name']} is {ram_ddr}.",
                ["motherboard", "ram"],
            )
        ram_sticks = int(ram["specs"].get("sticks", 2))
        ram_slots = int(mobo["specs"].get("ram_slots", 4))
        if ram_sticks > ram_slots:
            add_issue(
                "error",
                "Memory",
                "Not Enough RAM Slots",
                f"{ram['name']} has {ram_sticks} DIMMs, but {mobo['name']} only has {ram_slots} slots.",
                ["motherboard", "ram"],
            )
        if ram_sticks == 1 and ram_ddr in ("DDR4", "DDR5"):
            add_issue(
                "info",
                "Memory",
                "Single-Channel RAM Configuration",
                "Using a single stick halves memory bandwidth. Consider a 2-stick dual-channel kit for better gaming 1% lows.",
                ["ram"],
            )

    if cpu and ram:
        cpu_ddr_sup = [str(x).upper() for x in cpu["specs"].get("ddr_support", [])]
        ram_ddr = str(ram["specs"].get("ddr_type", "")).upper()
        if cpu_ddr_sup and ram_ddr and ram_ddr not in cpu_ddr_sup:
            add_issue(
                "error",
                "Memory",
                f"CPU Does Not Support {ram_ddr}",
                f"{cpu['name']} only supports {'/'.join(cpu_ddr_sup)} memory.",
                ["cpu", "ram"],
            )

    # 3. CPU Cooler checks
    if cpu and not cooler:
        inc = bool(cpu["specs"].get("included_cooler", False))
        if not inc:
            add_issue(
                "error",
                "Cooling",
                "CPU Cooler Required",
                f"{cpu['name']} does not ship with a stock cooler in the box. Add an Air or AIO cooler.",
                ["cpu", "cooler"],
            )
        else:
            add_issue(
                "info",
                "Cooling",
                "Using Boxed Stock Cooler",
                f"{cpu['name']} includes a stock cooler. It works fine at stock settings, though an aftermarket tower runs quieter.",
                ["cpu"],
            )

    if cpu and cooler:
        cpu_sock = str(cpu["specs"].get("socket", ""))
        c_sockets = [str(s) for s in cooler["specs"].get("sockets", [])]
        if cpu_sock and c_sockets and cpu_sock not in c_sockets:
            add_issue(
                "error",
                "Cooling",
                f"Cooler Missing {cpu_sock} Bracket",
                f"{cooler['name']} does not list support for socket {cpu_sock}.",
                ["cpu", "cooler"],
            )
        cpu_max_w = int(cpu["specs"].get("max_power_w", cpu.get("tdp_watts", 65)))
        cap_w = int(cooler["specs"].get("tdp_capacity_w", 150))
        if cap_w + 35 < cpu_max_w:
            add_issue(
                "error",
                "Cooling",
                "Insufficient Cooling Capacity",
                f"{cooler['name']} is rated for ~{cap_w}W while {cpu['name']} can hit {cpu_max_w}W under load.",
                ["cpu", "cooler"],
            )
        elif cap_w < cpu_max_w:
            add_issue(
                "warning",
                "Cooling",
                "Tight Thermal Headroom",
                f"{cooler['name']} (~{cap_w}W) is close to {cpu['name']}'s {cpu_max_w}W peak. Expect higher fan speeds under heavy multi-core loads.",
                ["cpu", "cooler"],
            )

    # 4. Physical Clearances (mm)
    gpu_len = int(gpu["specs"].get("length_mm", 0)) if gpu else 0
    case_max_gpu = int(case["specs"].get("max_gpu_mm", 0)) if case else 0
    gpu_margin = (case_max_gpu - gpu_len) if (gpu and case and case_max_gpu > 0) else None
    gpu_fit = "ok"
    if gpu and case and gpu_len and case_max_gpu:
        if gpu_len > case_max_gpu:
            gpu_fit = "fail"
            add_issue(
                "error",
                "Clearance",
                f"GPU Too Long ({gpu_len}mm > {case_max_gpu}mm)",
                f"{gpu['name']} ({gpu_len}mm) exceeds {case['name']}'s maximum GPU clearance ({case_max_gpu}mm) by {gpu_len - case_max_gpu}mm.",
                ["gpu", "case"],
            )
        elif gpu_margin is not None and gpu_margin < 15:
            gpu_fit = "tight"
            add_issue(
                "warning",
                "Clearance",
                f"Tight GPU Clearance ({gpu_margin}mm margin)",
                f"{gpu['name']} leaves only {gpu_margin}mm before the front fans/panel in {case['name']}. Watch front radiator clearance.",
                ["gpu", "case"],
            )

    cooler_type = str(cooler["specs"].get("type", "Air")) if cooler else ""
    cooler_h = int(cooler["specs"].get("height_mm", 0)) if cooler else 0
    rad_size = int(cooler["specs"].get("rad_size_mm", 0)) if cooler else 0
    case_max_cooler = int(case["specs"].get("max_cooler_mm", 0)) if case else 0
    case_rads = [str(x) for x in case["specs"].get("rad_support", [])] if case else []

    cooler_margin = (case_max_cooler - cooler_h) if (cooler and case and cooler_type == "Air" and case_max_cooler > 0) else None
    cooler_fit = "ok"
    rad_fit = "ok"

    if cooler and case:
        if cooler_type == "Air" and cooler_h and case_max_cooler:
            if cooler_h > case_max_cooler:
                cooler_fit = "fail"
                add_issue(
                    "error",
                    "Clearance",
                    f"CPU Cooler Too Tall ({cooler_h}mm > {case_max_cooler}mm)",
                    f"{cooler['name']} ({cooler_h}mm) will hit the side panel of {case['name']} ({case_max_cooler}mm max).",
                    ["cooler", "case"],
                )
            elif cooler_margin is not None and cooler_margin < 5:
                cooler_fit = "tight"
                add_issue(
                    "warning",
                    "Clearance",
                    f"Tight Cooler Height ({cooler_margin}mm margin)",
                    f"{cooler['name']} leaves only {cooler_margin}mm to the side panel of {case['name']}.",
                    ["cooler", "case"],
                )
        elif cooler_type == "AIO" and rad_size:
            if str(rad_size) not in case_rads:
                rad_fit = "fail"
                sup_txt = ", ".join(f"{r}mm" for r in case_rads) if case_rads else "no AIO radiators"
                add_issue(
                    "error",
                    "Clearance",
                    f"{rad_size}mm Radiator Not Supported",
                    f"{cooler['name']} requires a {rad_size}mm mount, but {case['name']} only supports {sup_txt}.",
                    ["cooler", "case"],
                )

    ram_h = int(ram["specs"].get("height_mm", 34)) if ram else 0
    cooler_ram_clear = int(cooler["specs"].get("ram_clearance_mm", 99)) if cooler else 99
    ram_fit = "ok"
    if ram and cooler and cooler_type == "Air" and ram_h > cooler_ram_clear:
        ram_fit = "tight"
        add_issue(
            "warning",
            "Clearance",
            f"Tall RAM Under Dual-Tower Cooler ({ram_h}mm > {cooler_ram_clear}mm)",
            f"{ram['name']} ({ram_h}mm tall) may require raising the front fan of {cooler['name']} (clearance {cooler_ram_clear}mm), adding height.",
            ["ram", "cooler"],
        )

    # 5. Motherboard <-> Case form factor
    mobo_ff = str(mobo["specs"].get("form_factor", "")) if mobo else ""
    case_ffs = [str(x) for x in case["specs"].get("form_factors", [])] if case else []
    mobo_fit = "ok"
    if mobo and case and mobo_ff and case_ffs:
        if mobo_ff not in case_ffs:
            mobo_fit = "fail"
            add_issue(
                "error",
                "Form Factor",
                f"Motherboard Won't Fit Case ({mobo_ff})",
                f"{case['name']} supports {', '.join(case_ffs)} boards, not {mobo_ff} ({mobo['name']}).",
                ["motherboard", "case"],
            )

    # 6. PSU <-> Case form factor
    psu_ff = str(psu["specs"].get("form_factor", "ATX")) if psu else ""
    case_psu_ff = str(case["specs"].get("psu_form_factor", "ATX")) if case else ""
    psu_fit = "ok"
    if psu and case and psu_ff and case_psu_ff:
        if case_psu_ff == "SFX" and psu_ff == "ATX":
            psu_fit = "fail"
            add_issue(
                "error",
                "Form Factor",
                "ATX PSU Won't Fit SFF/ITX Case",
                f"{case['name']} requires an SFX/SFX-L power supply, not full-size ATX ({psu['name']}).",
                ["psu", "case"],
            )
        elif case_psu_ff == "ATX" and psu_ff in ("SFX", "SFX-L"):
            psu_fit = "tight"
            add_issue(
                "info",
                "Form Factor",
                "SFX PSU in ATX Case",
                f"{psu['name']} works in {case['name']} using an SFX-to-ATX bracket (usually included).",
                ["psu", "case"],
            )

    # 7. Storage M.2 slots & PCIe Gen checks
    all_storage = ([storage] if storage else []) + [s for s in extra_storage if s]
    m2_count = sum(1 for s in all_storage if "M.2" in str(s["specs"].get("form_factor", "")))
    if mobo and m2_count > 0:
        m2_slots = int(mobo["specs"].get("m2_slots", 2))
        if m2_count > m2_slots:
            add_issue(
                "error",
                "Storage",
                f"Too Many M.2 Drives ({m2_count} > {m2_slots})",
                f"{mobo['name']} only provides {m2_slots} M.2 NVMe slots.",
                ["storage", "motherboard"],
            )
        mobo_pcie = int(mobo["specs"].get("pcie_gen", 4))
        for s in all_storage:
            iface = str(s["specs"].get("interface", ""))
            if "Gen5" in iface and mobo_pcie < 5:
                add_issue(
                    "info",
                    "Bandwidth",
                    "Gen5 NVMe Running at Gen4 Speed",
                    f"{s['name']} will run at ~7,000 MB/s on {mobo['name']}'s PCIe {mobo_pcie}.0 M.2 slot.",
                    ["storage", "motherboard"],
                )
    if gpu and mobo:
        gpu_lanes = int(gpu["specs"].get("pcie_lanes", 16))
        mobo_pcie = int(mobo["specs"].get("pcie_gen", 4))
        if gpu_lanes <= 8 and mobo_pcie <= 3:
            add_issue(
                "warning",
                "Bandwidth",
                "PCIe 3.0 x8 GPU Bandwidth Bottleneck",
                f"{gpu['name']} uses an x8 interface and loses 5–12% FPS on PCIe 3.0 boards like {mobo['name']}.",
                ["gpu", "motherboard"],
            )

    # 8. Integrated graphics check (no GPU selected)
    if cpu and not gpu and not bool(cpu["specs"].get("igpu", False)):
        add_issue(
            "warning",
            "Display",
            "No Display Output (No iGPU / No GPU)",
            f"{cpu['name']} has no integrated graphics. You must add a dedicated GPU to get video output.",
            ["cpu", "gpu"],
        )

    # 9. Power & ATX 3.0 Transient Spike Analysis
    cpu_tdp = int(cpu.get("tdp_watts", 65)) if cpu else 0
    cpu_max_w = int(cpu["specs"].get("max_power_w", cpu_tdp * 1.25)) if cpu else 0
    gpu_tdp = int(gpu.get("tdp_watts", 0)) if gpu else 0
    gpu_spike = int(gpu["specs"].get("transient_spike_w", gpu_tdp * 1.5)) if gpu else 0
    rest_w = 55 + (len(all_storage) * 6) + (int(ram["specs"].get("sticks", 2)) * 5 if ram else 10) + (10 if cooler_type == "AIO" else 5)

    idle_w = round(35 + cpu_tdp * 0.18 + gpu_tdp * 0.08 + len(all_storage) * 2)
    gaming_load_w = round(rest_w + cpu_tdp * 0.85 + gpu_tdp * 0.96)
    peak_load_w = round(rest_w + cpu_max_w + gpu_tdp)
    transient_spike_w = round(rest_w + cpu_max_w + gpu_spike)
    recommended_psu_w = _round_psu_wattage(max(peak_load_w * 1.32, transient_spike_w * 1.08))

    selected_psu_w = int(psu["specs"].get("wattage", 0)) if psu else 0
    headroom_pct = round(((selected_psu_w - gaming_load_w) / max(selected_psu_w, 1)) * 100, 1) if selected_psu_w else 0
    atx_v = str(psu["specs"].get("atx_version", "2.x")) if psu else "2.x"
    atx3_ready = atx_v in ("3.0", "3.1")
    has_12v = bool(psu["specs"].get("has_12vhpwr", False)) if psu else False
    gpu_conn = str(gpu["specs"].get("power_connector", "")) if gpu else ""
    psu_tier = str(psu["specs"].get("tier", "C")) if psu else "C"

    efficiency_zone = "No PSU Selected"
    connector_status = "OK"
    if psu:
        load_ratio = gaming_load_w / max(selected_psu_w, 1)
        if selected_psu_w < peak_load_w:
            efficiency_zone = "Underpowered"
            add_issue(
                "error",
                "Power",
                f"PSU Underpowered ({selected_psu_w}W < {peak_load_w}W peak)",
                f"Peak sustained load is ~{peak_load_w}W (transient spikes ~{transient_spike_w}W). Upgrade to at least a {recommended_psu_w}W PSU.",
                ["psu", "gpu"],
            )
        elif selected_psu_w < recommended_psu_w:
            efficiency_zone = "High Load"
            add_issue(
                "warning",
                "Power",
                f"Tight PSU Headroom ({selected_psu_w}W vs {recommended_psu_w}W rec.)",
                f"System works, but gaming load sits at {int(load_ratio * 100)}% of rated capacity. {recommended_psu_w}W is recommended for quieter operation and spikes.",
                ["psu"],
            )
        elif load_ratio <= 0.42 and selected_psu_w >= 850:
            efficiency_zone = "Oversized (Extra Headroom)"
        else:
            efficiency_zone = "Optimal (50-75% Load)"

        if gpu_conn in ("12V-2x6", "12VHPWR"):
            if has_12v:
                connector_status = f"Native {gpu_conn} cable included"
            else:
                connector_status = "Requires 2-3x 8-pin to 12VHPWR adapter"
                add_issue(
                    "warning",
                    "Power",
                    f"Non-ATX 3.x PSU with {gpu_conn} GPU",
                    f"{gpu['name']} uses a {gpu_conn} connector. {psu['name']} lacks a native cable — use the GPU's included adapter securely or pick an ATX 3.1 PSU.",
                    ["psu", "gpu"],
                )
        if gpu_tdp >= 280 and not atx3_ready:
            add_issue(
                "warning",
                "Power",
                "Transient Spike Advisory (ATX 2.x PSU)",
                f"High-power GPUs ({gpu_tdp}W TDP) can briefly spike to ~{gpu_spike}W. ATX 3.0/3.1 PSUs handle 2x excursions reliably.",
                ["psu", "gpu"],
            )
        if gpu_tdp >= 220 and psu_tier == "C":
            add_issue(
                "warning",
                "Power",
                "Entry-Tier PSU with Mid/High-End GPU",
                f"{psu['name']} is C-tier. Consider an A/B-tier 80+ Gold unit for ripple suppression and long-term reliability.",
                ["psu"],
            )

    # 10. Used-market safety advisory
    if used_mode:
        risky = []
        if psu:
            risky.append("PSU")
        if storage:
            risky.append("SSD/Storage")
        if risky:
            add_issue(
                "info",
                "Used Market",
                f"Buy {' & '.join(risky)} New if Possible",
                "Used CPUs, GPUs, cases, and RAM offer great value, but PSUs and NVMe SSDs carry wear/warranty risks — buying them new is recommended.",
                (["psu"] if psu else []) + (["storage"] if storage else []),
            )

    # 11. Thermals & Acoustics estimator
    airflow_score = int(case["specs"].get("airflow_score", 7)) if case else 7
    cooler_cap = int(cooler["specs"].get("tdp_capacity_w", 120)) if cooler else 95
    cooler_noise = int(cooler["specs"].get("noise_dba", 30)) if cooler else 32
    cpu_load_ratio = min(1.3, (cpu_max_w / max(cooler_cap, 65)))
    est_cpu_temp = round(min(97, max(50, 44 + cpu_load_ratio * 28 + (9 - airflow_score) * 2.1)), 1)
    gpu_heat_factor = min(1.2, gpu_tdp / 350.0) if gpu_tdp else 0.0
    est_gpu_temp = round(min(89, max(45, 52 + gpu_heat_factor * 20 + (9 - airflow_score) * 2.4)), 1) if gpu else 0
    est_noise_dba = round(min(46, max(21, cooler_noise + (cpu_load_ratio - 0.5) * 6 + gpu_heat_factor * 5 - (airflow_score - 7) * 0.8)), 1)
    airflow_grade = "S" if airflow_score >= 10 else ("A" if airflow_score >= 8 else ("B" if airflow_score >= 6 else "C"))
    heat_btu = round(gaming_load_w * 3.412)

    # 12. Aesthetic Cohesion Meter
    styled_slots = ["gpu", "motherboard", "ram", "case", "cooler", "psu"]
    colors: Dict[str, int] = {}
    rgb_count = 0
    present_styled = 0
    for sl in styled_slots:
        pt = resolved_parts.get(sl)
        if not pt:
            continue
        present_styled += 1
        c = str(pt.get("color", "black")).lower()
        colors[c] = colors.get(c, 0) + 1
        if pt.get("has_rgb"):
            rgb_count += 1
    if present_styled > 0:
        dom_color, dom_count = max(colors.items(), key=lambda kv: kv[1])
        cohesion = round((dom_count / present_styled) * 100)
        if dom_color == "white" and cohesion >= 65:
            dom_theme = "All-White Studio"
        elif dom_color == "wood":
            dom_theme = "Wood / Minimalist"
        elif rgb_count >= 3 and dom_color == "black":
            dom_theme = "RGB Showcase"
        elif dom_color == "black" and rgb_count <= 1 and cohesion >= 75:
            dom_theme = "Stealth Black"
        elif cohesion >= 70:
            dom_theme = f"{dom_color.title()} Theme"
        else:
            dom_theme = "Mixed Aesthetic"
        mismatches = [
            f"{sl.upper()}: {resolved_parts[sl]['color']}"
            for sl in styled_slots
            if resolved_parts.get(sl) and str(resolved_parts[sl].get("color", "black")).lower() != dom_color
        ]
    else:
        dom_theme = "None"
        cohesion = 100
        mismatches = []

    err_count = sum(1 for i in issues if i["severity"] == "error")
    warn_count = sum(1 for i in issues if i["severity"] == "warning")
    status = "error" if err_count > 0 else ("warning" if warn_count > 0 else "ok")
    score = max(0, min(100, 100 - err_count * 25 - warn_count * 7))

    return {
        "status": status,
        "score": score,
        "error_count": err_count,
        "warning_count": warn_count,
        "issues": issues,
        "clearances": {
            "gpu_length_mm": gpu_len,
            "case_max_gpu_mm": case_max_gpu,
            "gpu_margin_mm": gpu_margin,
            "gpu_fit": gpu_fit,
            "cooler_type": cooler_type,
            "cooler_height_mm": cooler_h,
            "case_max_cooler_mm": case_max_cooler,
            "cooler_margin_mm": cooler_margin,
            "cooler_fit": cooler_fit,
            "rad_size_mm": rad_size,
            "case_rad_support": case_rads,
            "rad_fit": rad_fit,
            "ram_height_mm": ram_h,
            "cooler_ram_clearance_mm": cooler_ram_clear,
            "ram_fit": ram_fit,
            "mobo_form_factor": mobo_ff,
            "case_form_factors": case_ffs,
            "mobo_fit": mobo_fit,
            "psu_form_factor": psu_ff,
            "case_psu_support": case_psu_ff,
            "psu_fit": psu_fit,
        },
        "power": {
            "idle_w": idle_w,
            "gaming_load_w": gaming_load_w,
            "peak_load_w": peak_load_w,
            "transient_spike_w": transient_spike_w,
            "recommended_psu_w": recommended_psu_w,
            "selected_psu_w": selected_psu_w,
            "headroom_pct": headroom_pct,
            "efficiency_zone": efficiency_zone,
            "atx3_ready": atx3_ready,
            "connector_status": connector_status,
        },
        "thermals_acoustics": {
            "estimated_cpu_temp_c": est_cpu_temp,
            "estimated_gpu_temp_c": est_gpu_temp,
            "estimated_noise_dba": est_noise_dba,
            "airflow_grade": airflow_grade,
            "airflow_score": airflow_score,
            "heat_output_btu": heat_btu,
        },
        "aesthetics": {
            "dominant_theme": dom_theme,
            "cohesion_score": cohesion,
            "mismatches": mismatches,
            "rgb_count": rgb_count,
        },
    }
