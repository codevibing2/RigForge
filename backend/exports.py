"""Multi-store cart optimizer, Markdown/CSV/JSON exporters & dynamic assembly/BIOS checklist."""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List, Optional

from .db import CURRENCY_SYMBOLS, Database

SLOT_LABELS = {
    "cpu": "CPU",
    "gpu": "Graphics Card",
    "motherboard": "Motherboard",
    "ram": "Memory (RAM)",
    "storage": "Primary Storage",
    "extra_storage": "Extra Storage",
    "psu": "Power Supply",
    "case": "PC Case",
    "cooler": "CPU Cooler",
    "monitor": "Monitor",
    "keyboard": "Keyboard",
    "mouse": "Mouse",
    "headset": "Headset",
}


def format_currency(amount: float, currency: str) -> str:
    sym = CURRENCY_SYMBOLS.get(currency, "$")
    if currency == "INR":
        n = int(round(amount))
        neg = n < 0
        s = str(abs(n))
        if len(s) > 3:
            last3 = s[-3:]
            rest = s[:-3]
            groups = []
            while len(rest) > 2:
                groups.append(rest[-2:])
                rest = rest[:-2]
            if rest:
                groups.append(rest)
            groups.reverse()
            s = ",".join(groups) + "," + last3
        return f"{'-' if neg else ''}{sym}{s}"
    return f"{sym}{amount:,.2f}"


def optimize_cart(
    resolved_items: List[Dict[str, Any]],
    db: Database,
    region: str,
    currency: str,
    tax_pct: float = 0.0,
    combo_discount_pct: float = 0.0,
    used_mode: bool = False,
) -> Dict[str, Any]:
    """Compare Best Split-Store Cart vs Best Single-Store Carts with shipping, tax & combo discount."""
    if not resolved_items:
        return {
            "split": {"subtotal": 0, "shipping": 0, "discount": 0, "tax": 0, "total": 0, "stores": [], "store_count": 0},
            "single_stores": [],
            "savings_vs_best_single": 0,
            "currency": currency,
        }

    # Fetch all store offers for each item in this region
    part_ids = [it["part"]["id"] for it in resolved_items]
    offers_map = db.get_offers_map(part_ids, region=region)
    store_meta = {s["id"]: s for s in db.list_stores(region=region)}

    # Split-store cart (uses user's chosen offer for each slot or cheapest in-stock)
    split_subtotal = 0.0
    used_stores: Dict[str, Dict[str, Any]] = {}
    live_items = [it for it in resolved_items if not it.get("no_live_listing") and not it.get("missing_from_catalog")]
    for it in live_items:
        p = it["part"]
        price = float(it["effective_price"])
        split_subtotal += price
        sid = it.get("selected_store_id") or "custom"
        sname = it.get("selected_store_name") or "Direct"
        ship = float(it.get("shipping_display", 0) or 0)
        entry = used_stores.setdefault(
            sid,
            {"store_id": sid, "store_name": sname, "items": [], "subtotal": 0.0, "shipping": ship},
        )
        entry["items"].append({"slot": it["slot"], "name": p["name"], "price": price, "url": it.get("url", "")})
        entry["subtotal"] += price

    # Apply free shipping threshold if applicable
    split_shipping = 0.0
    for sid, entry in used_stores.items():
        cfg = (store_meta.get(sid) or {}).get("config") or {}
        free_above = float(cfg.get("free_shipping_above", 0) or 0)
        fee = float(cfg.get("shipping_fee", 0) or 0)
        fee_conv = db.convert_price(fee, (store_meta.get(sid) or {}).get("currency", currency), currency)
        if used_mode or (free_above > 0 and entry["subtotal"] >= free_above):
            entry["shipping"] = 0.0
        elif entry["shipping"] == 0 and fee_conv > 0:
            entry["shipping"] = fee_conv
        split_shipping += float(entry["shipping"])

    discount_amt = round(split_subtotal * (max(0.0, combo_discount_pct) / 100.0), 2)
    taxable = max(0.0, split_subtotal - discount_amt)
    tax_amt = round(taxable * (max(0.0, tax_pct) / 100.0), 2)
    split_total = round(taxable + tax_amt + split_shipping, 2)

    # Single-store comparison
    candidate_store_ids = set()
    for pid in part_ids:
        for off in offers_map.get(pid, []):
            if off["in_stock"]:
                candidate_store_ids.add(off["store_id"])

    single_results = []
    for sid in candidate_store_ids:
        st_sub = 0.0
        covered = 0
        missing = []
        st_name = (store_meta.get(sid) or {}).get("name", sid)
        for it in resolved_items:
            pid = it["part"]["id"]
            st_off = next((o for o in offers_map.get(pid, []) if o["store_id"] == sid and o["in_stock"]), None)
            if st_off:
                p_disp = db.convert_price(st_off["price_native"], st_off["currency"], currency)
                if used_mode:
                    p_disp *= float(it["part"].get("used_multiplier", 0.72))
                st_sub += p_disp
                covered += 1
            else:
                missing.append(SLOT_LABELS.get(it["slot"], it["slot"]))
        if covered == 0:
            continue
        cfg = (store_meta.get(sid) or {}).get("config") or {}
        fee = float(cfg.get("shipping_fee", 0) or 0)
        free_above = float(cfg.get("free_shipping_above", 0) or 0)
        ship = 0.0 if (used_mode or (free_above > 0 and st_sub >= free_above)) else db.convert_price(fee, (store_meta.get(sid) or {}).get("currency", currency), currency)
        st_disc = round(st_sub * (max(0.0, combo_discount_pct) / 100.0), 2)
        st_tax = round((st_sub - st_disc) * (max(0.0, tax_pct) / 100.0), 2)
        st_tot = round(st_sub - st_disc + st_tax + ship, 2)
        single_results.append(
            {
                "store_id": sid,
                "store_name": st_name,
                "covered": covered,
                "total_parts": len(resolved_items),
                "missing": missing,
                "subtotal": round(st_sub, 2),
                "shipping": round(ship, 2),
                "tax": st_tax,
                "discount": st_disc,
                "total": st_tot,
                "delta_vs_split": round(st_tot - split_total, 2) if covered == len(resolved_items) else None,
            }
        )

    single_results.sort(key=lambda x: (-x["covered"], x["total"]))
    full_coverage = [s for s in single_results if s["covered"] == len(resolved_items)]
    savings = round(full_coverage[0]["total"] - split_total, 2) if full_coverage else 0.0

    return {
        "currency": currency,
        "tax_pct": tax_pct,
        "combo_discount_pct": combo_discount_pct,
        "split": {
            "subtotal": round(split_subtotal, 2),
            "shipping": round(split_shipping, 2),
            "discount": discount_amt,
            "tax": tax_amt,
            "total": split_total,
            "store_count": len(used_stores),
            "stores": list(used_stores.values()),
        },
        "single_stores": single_results[:5],
        "savings_vs_best_single": savings,
    }


def export_markdown(
    build_name: str,
    resolved_items: List[Dict[str, Any]],
    analysis: Dict[str, Any],
    currency: str,
) -> str:
    """Export PCPartPicker/Reddit-friendly Markdown table."""
    compat = analysis.get("compatibility", {})
    power = compat.get("power", {})
    perf = analysis.get("performance", {})
    cart = analysis.get("cart", {}).get("split", {})

    lines = [
        f"### {build_name}",
        "",
        "| Type | Item | Store | Price |",
        "| :--- | :--- | :--- | ---: |",
    ]
    for it in resolved_items:
        label = SLOT_LABELS.get(it["slot"], it["slot"].title())
        name = it["part"]["name"]
        url = it.get("url", "")
        item_cell = f"[{name}]({url})" if url and url.startswith("http") else name
        store = it.get("selected_store_name", "—")
        price_str = format_currency(float(it["effective_price"]), currency)
        lines.append(f"| **{label}** | {item_cell} | {store} | {price_str} |")

    total_str = format_currency(float(cart.get("total", 0)), currency)
    lines.extend(
        [
            f"| | | **Total** | **{total_str}** |",
            "",
            f"- **Compatibility**: `{compat.get('status', 'ok').upper()}` ({compat.get('error_count', 0)} errors, {compat.get('warning_count', 0)} warnings)",
            f"- **Estimated Wattage**: `{power.get('gaming_load_w', 0)}W` gaming / `{power.get('peak_load_w', 0)}W` peak (Rec. `{power.get('recommended_psu_w', 0)}W` PSU)",
            f"- **Estimated Avg FPS**: 1080p `{perf.get('avg_fps', {}).get('1080p', 0)}` · 1440p `{perf.get('avg_fps', {}).get('1440p', 0)}` · 4K `{perf.get('avg_fps', {}).get('4K', 0)}`",
            "",
            "*Generated with RigForge PC Building Studio*",
        ]
    )
    return "\n".join(lines)


def export_csv(resolved_items: List[Dict[str, Any]], currency: str) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Category", "Part Name", "Brand", "Store", "Currency", "Price", "In Stock", "URL"])
    for it in resolved_items:
        p = it["part"]
        writer.writerow(
            [
                SLOT_LABELS.get(it["slot"], it["slot"]),
                p["name"],
                p.get("brand", ""),
                it.get("selected_store_name", ""),
                currency,
                round(float(it["effective_price"]), 2),
                "Yes" if it.get("in_stock", True) else "No",
                it.get("url", ""),
            ]
        )
    return buf.getvalue()


def generate_dynamic_checklist(
    resolved_parts: Dict[str, Any],
    compat: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Generate a dynamic, part-aware PC assembly & BIOS tuning checklist."""
    cpu = resolved_parts.get("cpu")
    gpu = resolved_parts.get("gpu")
    mobo = resolved_parts.get("motherboard")
    ram = resolved_parts.get("ram")
    storage = resolved_parts.get("storage")
    psu = resolved_parts.get("psu")
    case = resolved_parts.get("case")
    cooler = resolved_parts.get("cooler")
    monitor = resolved_parts.get("monitor")

    cpu_sock = str(cpu["specs"].get("socket", "")) if cpu else ""
    ddr_type = str(ram["specs"].get("ddr_type", "")) if ram else ""
    sticks = int(ram["specs"].get("sticks", 2)) if ram else 2
    cooler_type = str(cooler["specs"].get("type", "Air")) if cooler else "Stock"
    gpu_conn = str(gpu["specs"].get("power_connector", "")) if gpu else ""
    bios_note = str(cpu["specs"].get("bios_note", "")) if cpu else ""
    m2_iface = str(storage["specs"].get("interface", "")) if storage else ""

    groups = [
        {
            "id": "prep",
            "title": "1. Pre-Build Prep & Workspace",
            "items": [
                {"id": "prep_tools", "text": "Gather PH2 magnetic screwdriver, zip ties, USB flash drive (FAT32 for BIOS), and anti-static mat."},
                {"id": "prep_inspect", "text": "Inspect motherboard socket pins, GPU PCB, and tempered glass case panels before unboxing everything."},
                {"id": "prep_bios_usb", "text": f"Prepare latest BIOS on USB drive — {bios_note or 'good practice for stability and RAM compatibility.'}", "highlight": bool(bios_note)},
            ],
        },
        {
            "id": "bench",
            "title": "2. Motherboard & Core Assembly",
            "items": [
                {"id": "bench_cpu", "text": f"Install {cpu['name'] if cpu else 'CPU'} gently aligning the golden triangle corner marker (zero force on pins)."},
                {
                    "id": "bench_ram",
                    "text": (
                        f"Install {sticks}-stick {ddr_type} kit into slots A2 & B2 (2nd and 4th from CPU) for dual-channel stability."
                        if sticks == 2 and (mobo and int(mobo["specs"].get("ram_slots", 4)) >= 4)
                        else f"Firmly seat {ram['name'] if ram else 'RAM'} until side latches click cleanly."
                    ),
                },
                {
                    "id": "bench_nvme",
                    "text": (
                        f"Install {storage['name']} in the top CPU-linked M2_1 slot and remove the blue protective film from the heatsink thermal pad."
                        if "NVMe" in m2_iface
                        else "Mount SATA/HDD storage drives and route SATA data + power cables."
                    ),
                },
                {
                    "id": "bench_cooler_pre",
                    "text": (
                        f"Remove the plastic peel sticker from {cooler['name']} coldplate before mounting the pump block!"
                        if cooler_type == "AIO"
                        else f"Peel protective plastic off the cooler base and apply a pea/X pattern of thermal paste ({cooler['name'] if cooler else 'stock cooler'})."
                    ),
                    "highlight": True,
                },
            ],
        },
        {
            "id": "case_power",
            "title": "3. Case Mounting & Power Routing",
            "items": [
                {"id": "case_standoffs", "text": f"Verify brass standoffs in {case['name'] if case else 'your case'} match {mobo['specs'].get('form_factor', 'ATX') if mobo else 'ATX'} motherboard holes."},
                {"id": "case_psu", "text": f"Mount {psu['name'] if psu else 'PSU'} with intake fan facing filtered vent; pre-plug 24-pin ATX, 8-pin EPS CPU, and GPU power cables."},
                {
                    "id": "case_aio_rad",
                    "text": (
                        f"Mount {cooler['specs'].get('rad_size_mm', 240)}mm AIO radiator higher than the pump block (top exhaust preferred) and plug pump cable into AIO_PUMP header."
                        if cooler_type == "AIO"
                        else "Connect CPU fan(s) to CPU_FAN header and case fans to SYS_FAN/CHA_FAN headers."
                    ),
                },
                {"id": "case_front_panel", "text": "Connect front panel USB-C, USB 3.0, HD Audio, and tiny Power/Reset switch headers."},
            ],
        },
        {
            "id": "gpu_final",
            "title": "4. GPU Installation & Final Check",
            "items": [
                {"id": "gpu_slot", "text": f"Seat {gpu['name'] if gpu else 'GPU'} into top metal-reinforced PCIe x16 slot until the retention tab clicks."},
                {
                    "id": "gpu_power",
                    "text": (
                        f"CRITICAL: Fully seat the {gpu_conn} connector flush with zero gap, and keep at least 35mm straight cable run before bending."
                        if gpu_conn in ("12V-2x6", "12VHPWR")
                        else f"Connect separate PCIe power cables ({gpu_conn or '8-pin'}) from PSU to GPU — avoid daisy-chaining if possible."
                    ),
                    "highlight": gpu_conn in ("12V-2x6", "12VHPWR"),
                },
                {"id": "gpu_hdmi_dp", "text": "Plug your monitor DisplayPort/HDMI cable into the GRAPHICS CARD (horizontal ports), not the motherboard I/O!"},
            ],
        },
        {
            "id": "bios",
            "title": "5. First Boot & BIOS Tuning",
            "items": [
                {
                    "id": "bios_mem",
                    "text": (
                        f"Enable AMD EXPO profile for {ram['specs'].get('speed_mts', 6000) if ram else 6000} MT/s + Memory Context Restore for faster AM5 boot times."
                        if cpu_sock == "AM5"
                        else f"Enable {'XMP' if ddr_type in ('DDR4', 'DDR5') else 'XMP/EXPO'} memory profile in BIOS so RAM runs at rated speed."
                    ),
                    "highlight": True,
                },
                {"id": "bios_rebar", "text": "Enable Above 4G Decoding + Resizable BAR (Smart Access Memory) for free gaming FPS uplift."},
                {"id": "bios_fan", "text": "Set PWM fan curves to Silent/Balanced mode and verify idle CPU temp is under 50°C."},
                *(
                    [{"id": "bios_intel_pl", "text": "Verify Intel Default Power Limits (PL1/PL2) and latest microcode BIOS 0x12B are active.", "highlight": True}]
                    if cpu_sock == "LGA1700" and cpu and "14" in cpu["name"]
                    else []
                ),
            ],
        },
        {
            "id": "os_test",
            "title": "6. OS, Drivers & Stress Testing",
            "items": [
                {"id": "os_drivers", "text": "Install motherboard chipset drivers first, then latest GPU driver (NVIDIA/AMD/Intel) and Windows updates."},
                {
                    "id": "os_hz",
                    "text": (
                        f"Set Windows Display refresh rate to {monitor['specs'].get('refresh_hz', 144)}Hz and enable G-Sync/FreeSync."
                        if monitor
                        else "Set Windows Display refresh rate to your monitor's maximum Hz (it defaults to 60Hz!)."
                    ),
                },
                {"id": "os_stress", "text": "Run 15 min Cinebench / 3DMark / OCCT while watching temps in HWiNFO64 to confirm stable clocks & cooling."},
            ],
        },
    ]
    return groups
