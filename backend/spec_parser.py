"""Intelligent PC hardware title/description parser and spec normalizer."""

from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional, Tuple

KNOWN_BRANDS: List[Tuple[str, str]] = [
    ("cooler master", "Cooler Master"),
    ("super flower", "Super Flower"),
    ("fractal design", "Fractal Design"),
    ("ant esports", "Ant Esports"),
    ("lian li", "Lian Li"),
    ("sk hynix", "SK Hynix"),
    ("western digital", "WD"),
    ("be quiet!", "be quiet!"),
    ("be quiet", "be quiet!"),
    ("teamgroup", "TeamGroup"),
    ("team group", "TeamGroup"),
    ("g.skill", "G.Skill"),
    ("gskill", "G.Skill"),
    ("deepcool", "DeepCool"),
    ("thermalright", "Thermalright"),
    ("thermaltake", "Thermaltake"),
    ("powercolor", "PowerColor"),
    ("silverstone", "SilverStone"),
    ("steelseries", "SteelSeries"),
    ("hyperx", "HyperX"),
    ("keychron", "Keychron"),
    ("logitech", "Logitech"),
    ("alienware", "Alienware"),
    ("gigabyte", "Gigabyte"),
    ("aorus", "Gigabyte"),
    ("sapphire", "Sapphire"),
    ("seasonic", "Seasonic"),
    ("kingston", "Kingston"),
    ("crucial", "Crucial"),
    ("samsung", "Samsung"),
    ("corsair", "Corsair"),
    ("montech", "Montech"),
    ("phanteks", "Phanteks"),
    ("noctua", "Noctua"),
    ("arctic", "Arctic"),
    ("asrock", "ASRock"),
    ("inno3d", "Inno3D"),
    ("colorful", "Colorful"),
    ("galax", "Galax"),
    ("zotac", "Zotac"),
    ("pny", "PNY"),
    ("nvidia", "NVIDIA"),
    ("intel", "Intel"),
    ("amd", "AMD"),
    ("asus", "ASUS"),
    ("rog", "ASUS"),
    ("msi", "MSI"),
    ("nzxt", "NZXT"),
    ("adata", "ADATA"),
    ("xpg", "ADATA"),
    ("lexar", "Lexar"),
    ("kioxia", "Kioxia"),
    ("patriot", "Patriot"),
    ("razer", "Razer"),
    ("benq", "BenQ"),
    ("zowie", "BenQ"),
    ("acer", "Acer"),
    ("dell", "Dell"),
    ("lg", "LG"),
    ("aoc", "AOC"),
    ("viewsonic", "ViewSonic"),
    ("wd", "WD"),
    ("hyte", "HYTE"),
    ("xfx", "XFX"),
    ("palit", "Palit"),
    ("gainward", "Gainward"),
    ("circle", "Circle"),
    ("zebronics", "Zebronics"),
    ("antpc", "Ant PC"),
    ("evga", "EVGA"),
    ("kuro", "Kuro"),
    ("rk", "Royal Kludge"),
    ("royal kludge", "Royal Kludge"),
    ("aula", "AULA"),
    ("pulsar", "Pulsar"),
    ("lamzu", "Lamzu"),
    ("sennheiser", "Sennheiser"),
    ("beyerdynamic", "Beyerdynamic"),
    ("audio-technica", "Audio-Technica"),
    ("jbl", "JBL"),
    ("sony", "Sony"),
    ("lenovo", "Lenovo"),
    ("apple", "Apple"),
    ("microsoft", "Microsoft"),
    ("honor", "Honor"),
    ("infinix", "Infinix"),
    ("xiaomi", "Xiaomi"),
    ("vaio", "VAIO"),
    ("hp", "HP"),
]

# Pre-built desktop / Mini-PC / All-in-One desktop patterns (excluded from desktop component slots)
_PREBUILT_STRONG_RE = re.compile(
    r"\b("
    r"pre[\-\s]?built|gaming\s+pc\s+build|custom\s+pc|gaming\s+desktop|desktop\s+pc|"
    r"tower\s+pc(?!\s*(?:cabinet|case|chassis))|mini[\-\s]?pc|barebone\s+pc|ideacentre|omnidesk|optiplex|prodesk|"
    r"elitedesk|thinkcentre|nuc\s*\d{1,2}|nuc\d{2}[a-z]"
    r")\b",
    re.IGNORECASE,
)
_AIO_COOLER_RE = re.compile(
    r"\b(liquid\s+cooler|cpu\s+cooler|water\s+cooler|aio\s+cooler|aio\s+liquid|"
    r"liquid\s+freezer|radiator|240mm|280mm|360mm|420mm|argb\s+all[\-\s]?in[\-\s]?one)\b",
    re.IGNORECASE,
)
_AIO_DESKTOP_RE = re.compile(r"\ball[\-\s]?in[\-\s]?one\b", re.IGNORECASE)
_AIO_PC_SIGNAL_RE = re.compile(
    r"\b(all[\-\s]?in[\-\s]?one\s+(?:pc|desktop)|windows\s*1[01]|win\s*1[01]|"
    r"core\s+i[3579]|core\s+[3579]\s+\d{3}u|ryzen\s+[3579]|ssd|m365|office\s+home)\b",
    re.IGNORECASE,
)

# Laptop / Notebook accessories that are NOT actual laptops
_LAPTOP_ACCESSORY_RE = re.compile(
    r"\b("
    r"cooling\s+pad|cooler\s+pad|laptop\s+stand|notebook\s+stand|laptop\s+bag|"
    r"backpack|sleeve|carrying\s+case|laptop\s+charger|power\s+adapter|ac\s+adapter|"
    r"laptop\s+battery|keyboard\s+cover|screen\s+guard|screen\s+protector|"
    r"docking\s+station|so[\-\s]?dimm|laptop\s+ram|laptop\s+memory|notebook\s+memory|"
    r"notebook\s+ram|laptop\s+ssd"
    r")\b",
    re.IGNORECASE,
)

# Unambiguous laptop/notebook family keywords (checked BEFORE desktop GPU/CPU/RAM rules)
_LAPTOP_STRONG_RE = re.compile(
    r"\b("
    r"laptop|notebook|vivobook|zenbook|rog\s+zephyrus|zephyrus|ideapad|loq|victus|"
    r"macbook|thinkpad|pavilion|inspiron|xps|katana|cyborg|thin\s+15|thin\s+gf|"
    r"bravo(?:\s+1[567])?|alpha\s+15|helios|aspire|swift\s+\d|travelmate|latitude|"
    r"vostro|probook|elitebook|envy\s+x360|spectre|razer\s+blade|chromebook|"
    r"modern\s+1[45]|prestige\s+1[3456]|sword\s+1[567]|crosshair\s+1[567]|"
    r"vector\s+gp|2[\-\s]?in[\-\s]?1\s+(?:copilot|laptop|pc|touch)"
    r")\b",
    re.IGNORECASE,
)

# Dual-use sub-brands used for BOTH laptops and desktop components (motherboards/GPUs/RAM/SSDs/monitors)
_LAPTOP_DUAL_BRAND_RE = re.compile(
    r"\b(rog\s+strix|tuf\s+gaming|legion|omen|predator|nitro|raider|stealth)\b",
    re.IGNORECASE,
)
_STANDALONE_DESKTOP_COMP_RE = re.compile(
    r"\b("
    r"motherboard|mainboard|graphics?\s+card|video\s+card|power\s+supply|smps|"
    r"cabinet|chassis|mid[\-\s]?tower|full[\-\s]?tower|mini[\-\s]?tower|"
    r"gaming\s+monitor|pc\s+monitor|monitor|curved\s+(?:full\s+hd|qhd|uhd|gaming|led|va|ips)|"
    r"(?:2[1-9]|3[0-9]|4[0-9])(?:\.\d)?\s*(?:\"|″|\-?inch)|"
    r"liquid\s+cooler|air\s+cooler|cpu\s+cooler|"
    r"desktop\s+ram|desktop\s+memory|udimm|solid\s+state\s+drive|internal\s+ssd|"
    r"m\.2\s+nvme|nvme\s+m\.2|m\.2\s+2280|m\.2\s+ssd|nvme\s+gen\d|pcie\s+gen\s*\d|"
    r"enclosure|gaming\s+mouse|wireless\s+mouse|"
    r"mechanical\s+keyboard|gaming\s+keyboard|gaming\s+headset|headset|headphones?|"
    r"mousepad|chair|pallas|talos|hera|apollo|gm\d{1,4}|xv\d{3}|vg\d{3}|ed\d{3}"
    r")\b",
    re.IGNORECASE,
)
_LAPTOP_SYSTEM_SIGNAL_RE = re.compile(
    r"(?:\b("
    r"windows\s*1[01]|win\s*1[01]|ms\s*office|mso\s*20\d\d|office\s+home|"
    r"wuxga|wqxga|scar\s*1[5678]|g1[45678]|a1[4567]|f1[567]|v\s*1[56]|"
    r"nitro\s*5|nitro\s*v|nitro\s*1[567]|omen\s*1[567]|"
    r"legion\s*(?:5|7|9|pro|slim)|triton|ge\d{2}|gs\d{2}|gp\d{2}|transcend|"
    r"i[3579][\-\s]?\d{4,5}h[x]?|ryzen\s+[3579]\s+\d{3,4}h[sx]?|"
    r"ryzen\s+[3579]\s+\d{4}u|core\s+ultra\s+[579]\s+\d{3}[huv]|"
    r"\d{2,3}gb\s+(?:ddr[45]|lpddr[45]x?)?\s*ram"
    r")\b|"
    r"\b(?:13\.3|13\.4|14(?:\.0)?|15\.3|15\.6|16(?:\.0)?|17\.3)\s*(?:\"|″|\-?inch\b))",
    re.IGNORECASE,
)
_LAPTOP_SCREEN_SIZE_RE = re.compile(
    r"\b(13\.3|13\.4|14(?:\.0)?|14\.5|15\.3|15\.6|16(?:\.0)?|17\.3)\s*(?:\"|″|\-?inch\b)",
    re.IGNORECASE,
)
_DESKTOP_COMPONENT_MODEL_RE = re.compile(
    r"\b("
    r"x870e?|x670e?|b850|b840|b650e?|a620|x570|b550|a520|b450|z890|b860|z790|b760|b660|h610|"
    r"vg\d{3}|xg\d{3}|pg\d{2,3}|gt\d{3}|650b|750b|850g|1000g|"
    r"rog[\-\s]strix[\-\s](?:rtx|rx|b\d{3}|x\d{3}|z\d{3})|"
    r"tuf[\-\s]gaming[\-\s](?:rtx|rx|b\d{3}|x\d{3}|z\d{3}|gt\d{3}|\d{3,4}[bgw])"
    r")\b",
    re.IGNORECASE,
)


def is_prebuilt_desktop(title: str) -> bool:
    """Return True if title describes a pre-built desktop, mini PC, or all-in-one desktop PC."""
    low = strip_html(title).lower()
    if not low:
        return False
    if _PREBUILT_STRONG_RE.search(low):
        # Guard against "Desktop Processor", "Desktop RAM", "Desktop Memory", "Desktop Internal HDD", "Mid Tower PC Cabinet/Case"
        if re.search(r"\b(?:desktop\s+(?:processor|cpu|ram|memory|internal|hard\s+drive|hdd|ssd)|(?:mid|full|mini)[\-\s]?tower\s+pc\s+(?:cabinet|case|chassis))\b", low):
            if not re.search(r"\b(pre[\-\s]?built|mini[\-\s]?pc|gaming\s+desktop|gaming\s+pc\s+build)\b", low):
                return False
        return True
    if _AIO_DESKTOP_RE.search(low):
        if _AIO_COOLER_RE.search(low):
            return False
        if _AIO_PC_SIGNAL_RE.search(low) or "pc" in low.split() or "desktop" in low:
            return True
    return False


def is_laptop_title(title: str, category_hint: str = "") -> bool:
    """Return True if title describes a laptop/notebook (checked BEFORE desktop GPU/CPU/RAM rules)."""
    clean = strip_html(title)
    if not clean:
        return False
    low = clean.lower()

    if _LAPTOP_ACCESSORY_RE.search(low):
        return False
    if is_prebuilt_desktop(clean):
        return False

    hint = (category_hint or "").lower().strip()
    if hint in ("laptop", "laptops", "notebook", "notebooks"):
        return True

    if _LAPTOP_STRONG_RE.search(low):
        return True

    if _LAPTOP_DUAL_BRAND_RE.search(low):
        if _LAPTOP_SYSTEM_SIGNAL_RE.search(low):
            return True
        if _STANDALONE_DESKTOP_COMP_RE.search(low) or _DESKTOP_COMPONENT_MODEL_RE.search(low):
            return False
        # Standalone desktop AIB GPUs like "ASUS ROG Strix GeForce RTX 5070 OC 12GB Black"
        if re.search(r"\b(?:geforce|rtx|radeon|rx)\s+\d{4}\b", low) and not re.search(
            r"\b(?:ryzen|core\s+i[3579]|core\s+ultra|ssd|ram|windows|win\s*1[01]|fhd|qhd|hz)\b", low
        ):
            return False
        return True

    # Laptop screen sizes (14", 15.6", 16", 17.3") combined with system specs (CPU / RAM / SSD / OS)
    if _LAPTOP_SCREEN_SIZE_RE.search(low):
        has_system_spec = bool(
            re.search(r"\b(ryzen|core\s+i[3579]|core\s+ultra|snapdragon|apple\s+m[1-5]|windows\s*1[01]|win\s*1[01]|ms\s*office|ssd)\b", low)
        )
        is_standalone_monitor = bool(re.search(r"\b(?:portable|gaming|pc|usb-c)?\s*monitor\b", low)) and not (
            re.search(r"\b(?:ram|ssd|windows\s*1[01]|win\s*1[01])\b", low)
        )
        if has_system_spec and not is_standalone_monitor:
            return True

    return False


NON_PART_BLACKLIST = [
    "prebuilt",
    "pre-built",
    "gaming pc build",
    "custom pc",
    "desktop pc",
    "gaming desktop",
    "mini pc",
    "gaming chair",
    "mousepad",
    "mouse pad",
    "desk mat",
    "thermal paste",
    "thermal compound",
    "thermal pad",
    "riser cable",
    "extension cable",
    "sleeved cable",
    "power cable",
    "hdmi cable",
    "displayport cable",
    "dp cable",
    "usb cable",
    "adapter",
    "dongle",
    "bracket",
    "gpu holder",
    "sag bracket",
    "anti-sag",
    "gpu support",
    "wrist rest",
    "keycap",
    "keycaps",
    "switch pack",
    "controller",
    "gamepad",
    "webcam",
    "microphone",
    "capture card",
    "router",
    "ups ",
    "surge protector",
    "cleaning kit",
    "screwdriver",
    "gift card",
    "combo pack",
    "bundle",
    "monitor arm",
    "speaker",
    "headset stand",
    "mouse bungee",
    "grip tape",
    "mouse skates",
    "fan hub",
    "rgb strip",
    "led strip",
    "ram cooler",
    "ssd heatsink",
    "nvme enclosure",
    "external ssd",
    "external hdd",
    "pendrive",
    "pen drive",
    "flash drive",
    "memory card",
    "sd card",
    "cooling pad",
    "laptop stand",
    "laptop bag",
    "so-dimm",
    "sodimm",
]

# CPU lookup table: regex pattern -> spec dict
CPU_SPECS_DB: List[Tuple[str, Dict[str, Any]]] = [
    # AMD Ryzen 9000 (AM5)
    (r"9950x3d", {"socket": "AM5", "cores": 16, "threads": 32, "boost_ghz": 5.7, "tdp_watts": 170, "max_power_w": 230, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 985, "work_score": 995, "pcie_gen": 5, "msrp_usd": 699, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9950x\b", {"socket": "AM5", "cores": 16, "threads": 32, "boost_ghz": 5.7, "tdp_watts": 170, "max_power_w": 230, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 910, "work_score": 975, "pcie_gen": 5, "msrp_usd": 649, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9900x3d", {"socket": "AM5", "cores": 12, "threads": 24, "boost_ghz": 5.5, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 965, "work_score": 890, "pcie_gen": 5, "msrp_usd": 599, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9900x\b", {"socket": "AM5", "cores": 12, "threads": 24, "boost_ghz": 5.6, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 895, "work_score": 870, "pcie_gen": 5, "msrp_usd": 499, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9850x3d", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.4, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 1000, "work_score": 780, "pcie_gen": 5, "msrp_usd": 499, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9800x3d", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.2, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 995, "work_score": 760, "pcie_gen": 5, "msrp_usd": 479, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9700x\b", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.5, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 870, "work_score": 740, "pcie_gen": 5, "msrp_usd": 359, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9600x\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.4, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 835, "work_score": 650, "pcie_gen": 5, "msrp_usd": 279, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    (r"9600\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.2, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 815, "work_score": 630, "pcie_gen": 5, "msrp_usd": 249, "bios_note": "AM5 800-series native; B650/X670 need BIOS update."}),
    # AMD Ryzen 7000 / 8000 (AM5)
    (r"7950x3d", {"socket": "AM5", "cores": 16, "threads": 32, "boost_ghz": 5.7, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 935, "work_score": 945, "pcie_gen": 5, "msrp_usd": 699}),
    (r"7950x\b", {"socket": "AM5", "cores": 16, "threads": 32, "boost_ghz": 5.7, "tdp_watts": 170, "max_power_w": 230, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 850, "work_score": 930, "pcie_gen": 5, "msrp_usd": 599}),
    (r"7900x3d", {"socket": "AM5", "cores": 12, "threads": 24, "boost_ghz": 5.6, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 885, "work_score": 810, "pcie_gen": 5, "msrp_usd": 599}),
    (r"7900x\b", {"socket": "AM5", "cores": 12, "threads": 24, "boost_ghz": 5.6, "tdp_watts": 170, "max_power_w": 230, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 835, "work_score": 825, "pcie_gen": 5, "msrp_usd": 549}),
    (r"7900\b", {"socket": "AM5", "cores": 12, "threads": 24, "boost_ghz": 5.4, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 820, "work_score": 790, "pcie_gen": 5, "msrp_usd": 429}),
    (r"7800x3d", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.0, "tdp_watts": 120, "max_power_w": 162, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 950, "work_score": 680, "pcie_gen": 5, "msrp_usd": 449}),
    (r"7700x\b", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.4, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 825, "work_score": 690, "pcie_gen": 5, "msrp_usd": 399}),
    (r"7700\b", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.3, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 805, "work_score": 670, "pcie_gen": 5, "msrp_usd": 329}),
    (r"7600x3d", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 4.7, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 880, "work_score": 560, "pcie_gen": 5, "msrp_usd": 299}),
    (r"7500x3d", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 4.5, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": False, "included_cooler": False, "perf_score": 860, "work_score": 545, "pcie_gen": 5, "msrp_usd": 269}),
    (r"7600x\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.3, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 790, "work_score": 585, "pcie_gen": 5, "msrp_usd": 299}),
    (r"7600\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.1, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 770, "work_score": 565, "pcie_gen": 5, "msrp_usd": 229}),
    (r"7500f\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.0, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": False, "included_cooler": True, "perf_score": 760, "work_score": 555, "pcie_gen": 5, "msrp_usd": 179}),
    (r"7400f\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 4.7, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": False, "included_cooler": True, "perf_score": 730, "work_score": 530, "pcie_gen": 5, "msrp_usd": 159}),
    (r"8700g\b", {"socket": "AM5", "cores": 8, "threads": 16, "boost_ghz": 5.1, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 680, "work_score": 635, "pcie_gen": 4, "msrp_usd": 329}),
    (r"8600g\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.0, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 620, "work_score": 510, "pcie_gen": 4, "msrp_usd": 229}),
    (r"8500g\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 5.0, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 560, "work_score": 450, "pcie_gen": 4, "msrp_usd": 179}),
    (r"8400f\b", {"socket": "AM5", "cores": 6, "threads": 12, "boost_ghz": 4.7, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR5"], "igpu": False, "included_cooler": True, "perf_score": 640, "work_score": 490, "pcie_gen": 4, "msrp_usd": 169}),
    # AMD Ryzen 5000 / 3000 (AM4)
    (r"5950x\b", {"socket": "AM4", "cores": 16, "threads": 32, "boost_ghz": 4.9, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 695, "work_score": 810, "pcie_gen": 4, "msrp_usd": 549}),
    (r"5700x3d", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.1, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 780, "work_score": 540, "pcie_gen": 4, "msrp_usd": 249}),
    (r"5800x3d", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.5, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 815, "work_score": 575, "pcie_gen": 4, "msrp_usd": 329}),
    (r"5900x[t]?\b", {"socket": "AM4", "cores": 12, "threads": 24, "boost_ghz": 4.8, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 680, "work_score": 690, "pcie_gen": 4, "msrp_usd": 399}),
    (r"5800x[t]?\b", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.7, "tdp_watts": 105, "max_power_w": 142, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 655, "work_score": 565, "pcie_gen": 4, "msrp_usd": 249}),
    (r"5700x\b", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": False, "perf_score": 635, "work_score": 540, "pcie_gen": 4, "msrp_usd": 199}),
    (r"5700g\b", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": True, "included_cooler": True, "perf_score": 580, "work_score": 510, "pcie_gen": 3, "msrp_usd": 199}),
    (r"5700\b", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 575, "work_score": 500, "pcie_gen": 3, "msrp_usd": 175}),
    (r"5600x[t]?\b", {"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 605, "work_score": 430, "pcie_gen": 4, "msrp_usd": 159}),
    (r"5600gt?\b", {"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": True, "included_cooler": True, "perf_score": 545, "work_score": 410, "pcie_gen": 3, "msrp_usd": 140}),
    (r"5600[tf]?\b", {"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.4, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 590, "work_score": 420, "pcie_gen": 4, "msrp_usd": 139}),
    (r"5500\b", {"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.2, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 500, "work_score": 370, "pcie_gen": 3, "msrp_usd": 99}),
    (r"5300g\b", {"socket": "AM4", "cores": 4, "threads": 8, "boost_ghz": 4.2, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": True, "included_cooler": True, "perf_score": 430, "work_score": 300, "pcie_gen": 3, "msrp_usd": 95}),
    (r"3700x\b", {"socket": "AM4", "cores": 8, "threads": 16, "boost_ghz": 4.4, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 505, "work_score": 445, "pcie_gen": 4, "msrp_usd": 169}),
    (r"3600\b", {"socket": "AM4", "cores": 6, "threads": 12, "boost_ghz": 4.2, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": False, "included_cooler": True, "perf_score": 465, "work_score": 350, "pcie_gen": 4, "msrp_usd": 109}),
    (r"3400g\b", {"socket": "AM4", "cores": 4, "threads": 8, "boost_ghz": 4.2, "tdp_watts": 65, "max_power_w": 88, "ddr_support": ["DDR4"], "igpu": True, "included_cooler": True, "perf_score": 340, "work_score": 240, "pcie_gen": 3, "msrp_usd": 89}),
    # Intel Core Ultra 200S (LGA1851)
    (r"285k\b", {"socket": "LGA1851", "cores": 24, "threads": 24, "boost_ghz": 5.7, "tdp_watts": 125, "max_power_w": 250, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 890, "work_score": 985, "pcie_gen": 5, "msrp_usd": 589}),
    (r"285\b", {"socket": "LGA1851", "cores": 24, "threads": 24, "boost_ghz": 5.6, "tdp_watts": 65, "max_power_w": 182, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 865, "work_score": 940, "pcie_gen": 5, "msrp_usd": 549}),
    (r"265k[f]?\b", {"socket": "LGA1851", "cores": 20, "threads": 20, "boost_ghz": 5.5, "tdp_watts": 125, "max_power_w": 250, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 860, "work_score": 905, "pcie_gen": 5, "msrp_usd": 394}),
    (r"265f?\b", {"socket": "LGA1851", "cores": 20, "threads": 20, "boost_ghz": 5.3, "tdp_watts": 65, "max_power_w": 182, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 830, "work_score": 865, "pcie_gen": 5, "msrp_usd": 374}),
    (r"245k[f]?\b", {"socket": "LGA1851", "cores": 14, "threads": 14, "boost_ghz": 5.2, "tdp_watts": 125, "max_power_w": 159, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": False, "perf_score": 815, "work_score": 780, "pcie_gen": 5, "msrp_usd": 309}),
    (r"235\b", {"socket": "LGA1851", "cores": 14, "threads": 14, "boost_ghz": 5.0, "tdp_watts": 65, "max_power_w": 121, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 775, "work_score": 725, "pcie_gen": 5, "msrp_usd": 247}),
    (r"225f?\b", {"socket": "LGA1851", "cores": 10, "threads": 10, "boost_ghz": 4.9, "tdp_watts": 65, "max_power_w": 121, "ddr_support": ["DDR5"], "igpu": True, "included_cooler": True, "perf_score": 740, "work_score": 640, "pcie_gen": 5, "msrp_usd": 221}),
    # Intel 14th / 13th / 12th Gen (LGA1700)
    (r"14900k[fs]?\b", {"socket": "LGA1700", "cores": 24, "threads": 32, "boost_ghz": 6.0, "tdp_watts": 125, "max_power_w": 253, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 910, "work_score": 955, "pcie_gen": 5, "msrp_usd": 589, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"14900f?\b", {"socket": "LGA1700", "cores": 24, "threads": 32, "boost_ghz": 5.8, "tdp_watts": 65, "max_power_w": 219, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 885, "work_score": 910, "pcie_gen": 5, "msrp_usd": 549, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"14700k[f]?\b", {"socket": "LGA1700", "cores": 20, "threads": 28, "boost_ghz": 5.6, "tdp_watts": 125, "max_power_w": 253, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 870, "work_score": 890, "pcie_gen": 5, "msrp_usd": 409, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"14700f?\b", {"socket": "LGA1700", "cores": 20, "threads": 28, "boost_ghz": 5.4, "tdp_watts": 65, "max_power_w": 219, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 845, "work_score": 845, "pcie_gen": 5, "msrp_usd": 384, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"14600k[f]?\b", {"socket": "LGA1700", "cores": 14, "threads": 20, "boost_ghz": 5.3, "tdp_watts": 125, "max_power_w": 181, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 835, "work_score": 740, "pcie_gen": 5, "msrp_usd": 319, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"14500\b", {"socket": "LGA1700", "cores": 14, "threads": 20, "boost_ghz": 5.0, "tdp_watts": 65, "max_power_w": 154, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 765, "work_score": 665, "pcie_gen": 5, "msrp_usd": 249}),
    (r"14400f?\b", {"socket": "LGA1700", "cores": 10, "threads": 16, "boost_ghz": 4.7, "tdp_watts": 65, "max_power_w": 148, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 710, "work_score": 560, "pcie_gen": 5, "msrp_usd": 221}),
    (r"14100f?\b", {"socket": "LGA1700", "cores": 4, "threads": 8, "boost_ghz": 4.7, "tdp_watts": 60, "max_power_w": 110, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 545, "work_score": 345, "pcie_gen": 5, "msrp_usd": 134}),
    (r"13900k[fs]?\b", {"socket": "LGA1700", "cores": 24, "threads": 32, "boost_ghz": 5.8, "tdp_watts": 125, "max_power_w": 253, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 890, "work_score": 930, "pcie_gen": 5, "msrp_usd": 569, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"13700k[f]?\b", {"socket": "LGA1700", "cores": 16, "threads": 24, "boost_ghz": 5.4, "tdp_watts": 125, "max_power_w": 253, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 845, "work_score": 825, "pcie_gen": 5, "msrp_usd": 409, "bios_note": "Update BIOS to Intel Default Settings microcode 0x12B."}),
    (r"13600k[f]?\b", {"socket": "LGA1700", "cores": 14, "threads": 20, "boost_ghz": 5.1, "tdp_watts": 125, "max_power_w": 181, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 815, "work_score": 710, "pcie_gen": 5, "msrp_usd": 319}),
    (r"13500\b", {"socket": "LGA1700", "cores": 14, "threads": 20, "boost_ghz": 4.8, "tdp_watts": 65, "max_power_w": 154, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 740, "work_score": 635, "pcie_gen": 5, "msrp_usd": 232}),
    (r"13400f?\b", {"socket": "LGA1700", "cores": 10, "threads": 16, "boost_ghz": 4.6, "tdp_watts": 65, "max_power_w": 148, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 685, "work_score": 530, "pcie_gen": 5, "msrp_usd": 221}),
    (r"13100f?\b", {"socket": "LGA1700", "cores": 4, "threads": 8, "boost_ghz": 4.5, "tdp_watts": 58, "max_power_w": 89, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 515, "work_score": 325, "pcie_gen": 5, "msrp_usd": 129}),
    (r"12900k[f]?\b", {"socket": "LGA1700", "cores": 16, "threads": 24, "boost_ghz": 5.2, "tdp_watts": 125, "max_power_w": 241, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 790, "work_score": 745, "pcie_gen": 5, "msrp_usd": 419}),
    (r"12700k[f]?\b", {"socket": "LGA1700", "cores": 12, "threads": 20, "boost_ghz": 5.0, "tdp_watts": 125, "max_power_w": 190, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 745, "work_score": 650, "pcie_gen": 5, "msrp_usd": 319}),
    (r"12700f?\b", {"socket": "LGA1700", "cores": 12, "threads": 20, "boost_ghz": 4.9, "tdp_watts": 65, "max_power_w": 180, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 725, "work_score": 625, "pcie_gen": 5, "msrp_usd": 289}),
    (r"12600k[f]?\b", {"socket": "LGA1700", "cores": 10, "threads": 16, "boost_ghz": 4.9, "tdp_watts": 125, "max_power_w": 150, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": False, "perf_score": 705, "work_score": 560, "pcie_gen": 5, "msrp_usd": 249}),
    (r"12400f?\b", {"socket": "LGA1700", "cores": 6, "threads": 12, "boost_ghz": 4.4, "tdp_watts": 65, "max_power_w": 117, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 620, "work_score": 435, "pcie_gen": 5, "msrp_usd": 179}),
    (r"12100f?\b", {"socket": "LGA1700", "cores": 4, "threads": 8, "boost_ghz": 4.3, "tdp_watts": 58, "max_power_w": 89, "ddr_support": ["DDR4", "DDR5"], "igpu": True, "included_cooler": True, "perf_score": 480, "work_score": 295, "pcie_gen": 5, "msrp_usd": 109}),
]

# GPU lookup table: regex pattern -> spec dict
GPU_SPECS_DB: List[Tuple[str, Dict[str, Any]]] = [
    (r"5090", {"chipset": "RTX 5090", "vram_gb": 32, "tdp_watts": 575, "transient_spike_w": 900, "length_mm": 335, "slots": 3.5, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 1000, "work_score": 1000, "cuda_ai_score": 1000, "rt_score": 1000, "bandwidth_gbps": 1792, "vendor_arch": "nvidia_50", "msrp_usd": 1999}),
    (r"5080", {"chipset": "RTX 5080", "vram_gb": 16, "tdp_watts": 360, "transient_spike_w": 580, "length_mm": 320, "slots": 3.0, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 850, "work_score": 840, "cuda_ai_score": 820, "rt_score": 860, "bandwidth_gbps": 960, "vendor_arch": "nvidia_50", "msrp_usd": 999}),
    (r"5070\s*ti", {"chipset": "RTX 5070 Ti", "vram_gb": 16, "tdp_watts": 300, "transient_spike_w": 480, "length_mm": 305, "slots": 2.5, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 735, "work_score": 740, "cuda_ai_score": 745, "rt_score": 755, "bandwidth_gbps": 896, "vendor_arch": "nvidia_50", "msrp_usd": 749}),
    (r"5070\b", {"chipset": "RTX 5070", "vram_gb": 12, "tdp_watts": 250, "transient_spike_w": 400, "length_mm": 285, "slots": 2.2, "power_connector": "12V-2x6", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 615, "work_score": 620, "cuda_ai_score": 620, "rt_score": 640, "bandwidth_gbps": 672, "vendor_arch": "nvidia_50", "msrp_usd": 549}),
    (r"5060\s*ti", {"chipset": "RTX 5060 Ti", "vram_gb": 16, "tdp_watts": 180, "transient_spike_w": 290, "length_mm": 250, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 5, "pcie_lanes": 8, "perf_score": 495, "work_score": 520, "cuda_ai_score": 540, "rt_score": 510, "bandwidth_gbps": 448, "vendor_arch": "nvidia_50", "msrp_usd": 429}),
    (r"5060\b", {"chipset": "RTX 5060", "vram_gb": 8, "tdp_watts": 145, "transient_spike_w": 240, "length_mm": 235, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 5, "pcie_lanes": 8, "perf_score": 420, "work_score": 410, "cuda_ai_score": 395, "rt_score": 430, "bandwidth_gbps": 448, "vendor_arch": "nvidia_50", "msrp_usd": 299}),
    (r"5050\b", {"chipset": "RTX 5050", "vram_gb": 8, "tdp_watts": 130, "transient_spike_w": 210, "length_mm": 220, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 5, "pcie_lanes": 8, "perf_score": 335, "work_score": 325, "cuda_ai_score": 320, "rt_score": 340, "bandwidth_gbps": 320, "vendor_arch": "nvidia_50", "msrp_usd": 249}),
    (r"4090", {"chipset": "RTX 4090", "vram_gb": 24, "tdp_watts": 450, "transient_spike_w": 720, "length_mm": 336, "slots": 3.5, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 910, "work_score": 920, "cuda_ai_score": 900, "rt_score": 905, "bandwidth_gbps": 1008, "vendor_arch": "nvidia_40", "msrp_usd": 1599}),
    (r"4080\s*super", {"chipset": "RTX 4080 Super", "vram_gb": 16, "tdp_watts": 320, "transient_spike_w": 520, "length_mm": 320, "slots": 3.0, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 765, "work_score": 760, "cuda_ai_score": 760, "rt_score": 780, "bandwidth_gbps": 736, "vendor_arch": "nvidia_40", "msrp_usd": 999}),
    (r"4080\b", {"chipset": "RTX 4080", "vram_gb": 16, "tdp_watts": 320, "transient_spike_w": 520, "length_mm": 320, "slots": 3.0, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 750, "work_score": 745, "cuda_ai_score": 745, "rt_score": 760, "bandwidth_gbps": 717, "vendor_arch": "nvidia_40", "msrp_usd": 1199}),
    (r"4070\s*ti\s*super", {"chipset": "RTX 4070 Ti Super", "vram_gb": 16, "tdp_watts": 285, "transient_spike_w": 450, "length_mm": 300, "slots": 2.5, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 680, "work_score": 690, "cuda_ai_score": 695, "rt_score": 700, "bandwidth_gbps": 672, "vendor_arch": "nvidia_40", "msrp_usd": 799}),
    (r"4070\s*ti\b", {"chipset": "RTX 4070 Ti", "vram_gb": 12, "tdp_watts": 285, "transient_spike_w": 450, "length_mm": 300, "slots": 2.5, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 635, "work_score": 620, "cuda_ai_score": 610, "rt_score": 650, "bandwidth_gbps": 504, "vendor_arch": "nvidia_40", "msrp_usd": 799}),
    (r"4070\s*super", {"chipset": "RTX 4070 Super", "vram_gb": 12, "tdp_watts": 220, "transient_spike_w": 360, "length_mm": 275, "slots": 2.2, "power_connector": "12VHPWR", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 595, "work_score": 585, "cuda_ai_score": 580, "rt_score": 610, "bandwidth_gbps": 504, "vendor_arch": "nvidia_40", "msrp_usd": 599}),
    (r"4070\b", {"chipset": "RTX 4070", "vram_gb": 12, "tdp_watts": 200, "transient_spike_w": 320, "length_mm": 265, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 525, "work_score": 520, "cuda_ai_score": 525, "rt_score": 540, "bandwidth_gbps": 504, "vendor_arch": "nvidia_40", "msrp_usd": 549}),
    (r"4060\s*ti", {"chipset": "RTX 4060 Ti", "vram_gb": 8, "tdp_watts": 160, "transient_spike_w": 260, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 415, "work_score": 400, "cuda_ai_score": 420, "rt_score": 430, "bandwidth_gbps": 288, "vendor_arch": "nvidia_40", "msrp_usd": 399}),
    (r"4060\b", {"chipset": "RTX 4060", "vram_gb": 8, "tdp_watts": 115, "transient_spike_w": 190, "length_mm": 225, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 345, "work_score": 335, "cuda_ai_score": 345, "rt_score": 360, "bandwidth_gbps": 272, "vendor_arch": "nvidia_40", "msrp_usd": 299}),
    (r"3090", {"chipset": "RTX 3090", "vram_gb": 24, "tdp_watts": 350, "transient_spike_w": 570, "length_mm": 320, "slots": 3.0, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 620, "work_score": 660, "cuda_ai_score": 710, "rt_score": 580, "bandwidth_gbps": 936, "vendor_arch": "nvidia_30", "msrp_usd": 1499}),
    (r"3080\s*ti", {"chipset": "RTX 3080 Ti", "vram_gb": 12, "tdp_watts": 350, "transient_spike_w": 560, "length_mm": 310, "slots": 2.8, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 595, "work_score": 590, "cuda_ai_score": 580, "rt_score": 560, "bandwidth_gbps": 912, "vendor_arch": "nvidia_30", "msrp_usd": 1199}),
    (r"3080\b", {"chipset": "RTX 3080", "vram_gb": 10, "tdp_watts": 320, "transient_spike_w": 520, "length_mm": 300, "slots": 2.7, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 545, "work_score": 540, "cuda_ai_score": 530, "rt_score": 510, "bandwidth_gbps": 760, "vendor_arch": "nvidia_30", "msrp_usd": 699}),
    (r"3070\s*ti", {"chipset": "RTX 3070 Ti", "vram_gb": 8, "tdp_watts": 290, "transient_spike_w": 460, "length_mm": 285, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 470, "work_score": 455, "cuda_ai_score": 445, "rt_score": 430, "bandwidth_gbps": 608, "vendor_arch": "nvidia_30", "msrp_usd": 599}),
    (r"3070\b", {"chipset": "RTX 3070", "vram_gb": 8, "tdp_watts": 220, "transient_spike_w": 360, "length_mm": 270, "slots": 2.2, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 435, "work_score": 420, "cuda_ai_score": 420, "rt_score": 400, "bandwidth_gbps": 448, "vendor_arch": "nvidia_30", "msrp_usd": 499}),
    (r"3060\s*ti", {"chipset": "RTX 3060 Ti", "vram_gb": 8, "tdp_watts": 200, "transient_spike_w": 320, "length_mm": 250, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 385, "work_score": 360, "cuda_ai_score": 370, "rt_score": 340, "bandwidth_gbps": 448, "vendor_arch": "nvidia_30", "msrp_usd": 399}),
    (r"3060\b", {"chipset": "RTX 3060", "vram_gb": 12, "tdp_watts": 170, "transient_spike_w": 270, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 310, "work_score": 330, "cuda_ai_score": 375, "rt_score": 280, "bandwidth_gbps": 360, "vendor_arch": "nvidia_30", "msrp_usd": 329}),
    (r"3050\b", {"chipset": "RTX 3050", "vram_gb": 6, "tdp_watts": 70, "transient_spike_w": 115, "length_mm": 200, "slots": 2.0, "power_connector": "Slot", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 210, "work_score": 195, "cuda_ai_score": 200, "rt_score": 180, "bandwidth_gbps": 168, "vendor_arch": "nvidia_30", "msrp_usd": 199}),
    (r"1660\s*(?:super|ti)", {"chipset": "GTX 1660 Super", "vram_gb": 6, "tdp_watts": 125, "transient_spike_w": 190, "length_mm": 215, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 3, "pcie_lanes": 16, "perf_score": 220, "work_score": 190, "cuda_ai_score": 150, "rt_score": 120, "bandwidth_gbps": 336, "vendor_arch": "nvidia_16", "msrp_usd": 229}),
    (r"1650\b", {"chipset": "GTX 1650", "vram_gb": 4, "tdp_watts": 75, "transient_spike_w": 115, "length_mm": 190, "slots": 2.0, "power_connector": "Slot", "pcie_gen": 3, "pcie_lanes": 16, "perf_score": 155, "work_score": 140, "cuda_ai_score": 100, "rt_score": 80, "bandwidth_gbps": 192, "vendor_arch": "nvidia_16", "msrp_usd": 149}),
    (r"9070\s*xt", {"chipset": "RX 9070 XT", "vram_gb": 16, "tdp_watts": 304, "transient_spike_w": 490, "length_mm": 310, "slots": 2.8, "power_connector": "2x8-pin", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 730, "work_score": 660, "cuda_ai_score": 560, "rt_score": 680, "bandwidth_gbps": 640, "vendor_arch": "amd_9000", "msrp_usd": 599}),
    (r"9070\b", {"chipset": "RX 9070", "vram_gb": 16, "tdp_watts": 220, "transient_spike_w": 360, "length_mm": 280, "slots": 2.2, "power_connector": "2x8-pin", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 625, "work_score": 560, "cuda_ai_score": 490, "rt_score": 580, "bandwidth_gbps": 640, "vendor_arch": "amd_9000", "msrp_usd": 549}),
    (r"9060\s*xt", {"chipset": "RX 9060 XT", "vram_gb": 16, "tdp_watts": 160, "transient_spike_w": 260, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 5, "pcie_lanes": 16, "perf_score": 470, "work_score": 435, "cuda_ai_score": 390, "rt_score": 430, "bandwidth_gbps": 320, "vendor_arch": "amd_9000", "msrp_usd": 349}),
    (r"7900\s*xtx", {"chipset": "RX 7900 XTX", "vram_gb": 24, "tdp_watts": 355, "transient_spike_w": 570, "length_mm": 325, "slots": 3.0, "power_connector": "3x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 785, "work_score": 680, "cuda_ai_score": 610, "rt_score": 605, "bandwidth_gbps": 960, "vendor_arch": "amd_7000", "msrp_usd": 999}),
    (r"7900\s*xt\b", {"chipset": "RX 7900 XT", "vram_gb": 20, "tdp_watts": 315, "transient_spike_w": 500, "length_mm": 315, "slots": 2.8, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 695, "work_score": 605, "cuda_ai_score": 540, "rt_score": 530, "bandwidth_gbps": 800, "vendor_arch": "amd_7000", "msrp_usd": 849}),
    (r"7900\s*gre", {"chipset": "RX 7900 GRE", "vram_gb": 16, "tdp_watts": 260, "transient_spike_w": 415, "length_mm": 295, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 605, "work_score": 520, "cuda_ai_score": 450, "rt_score": 470, "bandwidth_gbps": 576, "vendor_arch": "amd_7000", "msrp_usd": 549}),
    (r"7800\s*xt", {"chipset": "RX 7800 XT", "vram_gb": 16, "tdp_watts": 263, "transient_spike_w": 415, "length_mm": 280, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 545, "work_score": 465, "cuda_ai_score": 420, "rt_score": 420, "bandwidth_gbps": 624, "vendor_arch": "amd_7000", "msrp_usd": 499}),
    (r"7700\s*xt", {"chipset": "RX 7700 XT", "vram_gb": 12, "tdp_watts": 245, "transient_spike_w": 390, "length_mm": 275, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 465, "work_score": 395, "cuda_ai_score": 340, "rt_score": 360, "bandwidth_gbps": 432, "vendor_arch": "amd_7000", "msrp_usd": 449}),
    (r"7600\s*xt", {"chipset": "RX 7600 XT", "vram_gb": 16, "tdp_watts": 190, "transient_spike_w": 300, "length_mm": 250, "slots": 2.2, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 365, "work_score": 340, "cuda_ai_score": 325, "rt_score": 290, "bandwidth_gbps": 288, "vendor_arch": "amd_7000", "msrp_usd": 329}),
    (r"7600\b", {"chipset": "RX 7600", "vram_gb": 8, "tdp_watts": 165, "transient_spike_w": 265, "length_mm": 235, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 325, "work_score": 275, "cuda_ai_score": 225, "rt_score": 255, "bandwidth_gbps": 288, "vendor_arch": "amd_7000", "msrp_usd": 269}),
    (r"6800\s*xt", {"chipset": "RX 6800 XT", "vram_gb": 16, "tdp_watts": 300, "transient_spike_w": 460, "length_mm": 295, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 525, "work_score": 440, "cuda_ai_score": 380, "rt_score": 380, "bandwidth_gbps": 512, "vendor_arch": "amd_6000", "msrp_usd": 649}),
    (r"6800\b", {"chipset": "RX 6800", "vram_gb": 16, "tdp_watts": 250, "transient_spike_w": 390, "length_mm": 280, "slots": 2.2, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 465, "work_score": 395, "cuda_ai_score": 340, "rt_score": 340, "bandwidth_gbps": 512, "vendor_arch": "amd_6000", "msrp_usd": 579}),
    (r"6750\s*xt", {"chipset": "RX 6750 XT", "vram_gb": 12, "tdp_watts": 250, "transient_spike_w": 390, "length_mm": 270, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 415, "work_score": 340, "cuda_ai_score": 270, "rt_score": 290, "bandwidth_gbps": 432, "vendor_arch": "amd_6000", "msrp_usd": 429}),
    (r"6700\s*xt", {"chipset": "RX 6700 XT", "vram_gb": 12, "tdp_watts": 230, "transient_spike_w": 360, "length_mm": 267, "slots": 2.2, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 395, "work_score": 325, "cuda_ai_score": 260, "rt_score": 275, "bandwidth_gbps": 384, "vendor_arch": "amd_6000", "msrp_usd": 379}),
    (r"6650\s*xt", {"chipset": "RX 6650 XT", "vram_gb": 8, "tdp_watts": 180, "transient_spike_w": 280, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 315, "work_score": 255, "cuda_ai_score": 210, "rt_score": 220, "bandwidth_gbps": 280, "vendor_arch": "amd_6000", "msrp_usd": 299}),
    (r"6600\s*xt", {"chipset": "RX 6600 XT", "vram_gb": 8, "tdp_watts": 160, "transient_spike_w": 250, "length_mm": 235, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 295, "work_score": 240, "cuda_ai_score": 195, "rt_score": 210, "bandwidth_gbps": 256, "vendor_arch": "amd_6000", "msrp_usd": 279}),
    (r"6600\b", {"chipset": "RX 6600", "vram_gb": 8, "tdp_watts": 132, "transient_spike_w": 210, "length_mm": 220, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 255, "work_score": 210, "cuda_ai_score": 175, "rt_score": 185, "bandwidth_gbps": 224, "vendor_arch": "amd_6000", "msrp_usd": 229}),
    (r"6500\s*xt", {"chipset": "RX 6500 XT", "vram_gb": 4, "tdp_watts": 107, "transient_spike_w": 165, "length_mm": 195, "slots": 2.0, "power_connector": "1x6-pin", "pcie_gen": 4, "pcie_lanes": 4, "perf_score": 165, "work_score": 135, "cuda_ai_score": 110, "rt_score": 110, "bandwidth_gbps": 144, "vendor_arch": "amd_6000", "msrp_usd": 169}),
    (r"b580\b", {"chipset": "Arc B580", "vram_gb": 12, "tdp_watts": 190, "transient_spike_w": 300, "length_mm": 255, "slots": 2.2, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 370, "work_score": 360, "cuda_ai_score": 340, "rt_score": 335, "bandwidth_gbps": 456, "vendor_arch": "intel_arc", "msrp_usd": 249}),
    (r"b570\b", {"chipset": "Arc B570", "vram_gb": 10, "tdp_watts": 150, "transient_spike_w": 240, "length_mm": 240, "slots": 2.0, "power_connector": "1x8-pin", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 315, "work_score": 305, "cuda_ai_score": 285, "rt_score": 280, "bandwidth_gbps": 380, "vendor_arch": "intel_arc", "msrp_usd": 219}),
    (r"a770\b", {"chipset": "Arc A770", "vram_gb": 16, "tdp_watts": 225, "transient_spike_w": 350, "length_mm": 270, "slots": 2.5, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 350, "work_score": 380, "cuda_ai_score": 360, "rt_score": 320, "bandwidth_gbps": 560, "vendor_arch": "intel_arc", "msrp_usd": 329}),
    (r"a750\b", {"chipset": "Arc A750", "vram_gb": 8, "tdp_watts": 225, "transient_spike_w": 350, "length_mm": 265, "slots": 2.2, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 310, "work_score": 320, "cuda_ai_score": 280, "rt_score": 280, "bandwidth_gbps": 512, "vendor_arch": "intel_arc", "msrp_usd": 249}),
    (r"a580\b", {"chipset": "Arc A580", "vram_gb": 8, "tdp_watts": 185, "transient_spike_w": 290, "length_mm": 250, "slots": 2.0, "power_connector": "2x8-pin", "pcie_gen": 4, "pcie_lanes": 16, "perf_score": 255, "work_score": 260, "cuda_ai_score": 220, "rt_score": 225, "bandwidth_gbps": 512, "vendor_arch": "intel_arc", "msrp_usd": 179}),
    (r"a380\b", {"chipset": "Arc A380", "vram_gb": 6, "tdp_watts": 75, "transient_spike_w": 115, "length_mm": 190, "slots": 2.0, "power_connector": "Slot", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 135, "work_score": 160, "cuda_ai_score": 120, "rt_score": 110, "bandwidth_gbps": 186, "vendor_arch": "intel_arc", "msrp_usd": 129}),
    (r"rtx\s*a400\b", {"chipset": "RTX A400", "vram_gb": 4, "tdp_watts": 50, "transient_spike_w": 75, "length_mm": 163, "slots": 1.0, "power_connector": "Slot", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 95, "work_score": 140, "cuda_ai_score": 120, "rt_score": 85, "bandwidth_gbps": 96, "vendor_arch": "nvidia_30", "msrp_usd": 199}),
    (r"rtx\s*a1000\b", {"chipset": "RTX A1000", "vram_gb": 8, "tdp_watts": 50, "transient_spike_w": 80, "length_mm": 163, "slots": 1.0, "power_connector": "Slot", "pcie_gen": 4, "pcie_lanes": 8, "perf_score": 155, "work_score": 210, "cuda_ai_score": 190, "rt_score": 140, "bandwidth_gbps": 192, "vendor_arch": "nvidia_30", "msrp_usd": 420}),
    (r"gt\s*1030\b", {"chipset": "GT 1030", "vram_gb": 2, "tdp_watts": 30, "transient_spike_w": 45, "length_mm": 155, "slots": 1.0, "power_connector": "Slot", "pcie_gen": 3, "pcie_lanes": 4, "perf_score": 60, "work_score": 55, "cuda_ai_score": 30, "rt_score": 0, "bandwidth_gbps": 48, "vendor_arch": "nvidia_10", "msrp_usd": 89}),
    (r"gt\s*7[13]0\b", {"chipset": "GT 730", "vram_gb": 2, "tdp_watts": 25, "transient_spike_w": 35, "length_mm": 150, "slots": 1.0, "power_connector": "Slot", "pcie_gen": 2, "pcie_lanes": 8, "perf_score": 35, "work_score": 30, "cuda_ai_score": 10, "rt_score": 0, "bandwidth_gbps": 28, "vendor_arch": "nvidia_10", "msrp_usd": 59}),
]

CHIPSET_MAP: Dict[str, Dict[str, Any]] = {
    "X870E": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 4, "ram_slots": 4, "vrm_tier": "S", "perf_score": 960, "work_score": 960},
    "X870": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 3, "ram_slots": 4, "vrm_tier": "S", "perf_score": 920, "work_score": 920},
    "B850": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 3, "ram_slots": 4, "vrm_tier": "A", "perf_score": 850, "work_score": 840},
    "B840": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 2, "vrm_tier": "B", "perf_score": 680, "work_score": 660},
    "X670E": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 4, "ram_slots": 4, "vrm_tier": "S", "perf_score": 910, "work_score": 910},
    "X670": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 3, "ram_slots": 4, "vrm_tier": "A", "perf_score": 870, "work_score": 870},
    "B650E": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 3, "ram_slots": 4, "vrm_tier": "A", "perf_score": 840, "work_score": 830},
    "B650": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 4, "vrm_tier": "A", "perf_score": 780, "work_score": 760},
    "A620": {"socket": "AM5", "default_ddr": "DDR5", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 2, "vrm_tier": "C", "perf_score": 560, "work_score": 540},
    "X570": {"socket": "AM4", "default_ddr": "DDR4", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 4, "vrm_tier": "A", "perf_score": 670, "work_score": 660},
    "B550": {"socket": "AM4", "default_ddr": "DDR4", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 4, "vrm_tier": "B", "perf_score": 580, "work_score": 560},
    "A520": {"socket": "AM4", "default_ddr": "DDR4", "pcie_gen": 3, "m2_slots": 1, "ram_slots": 2, "vrm_tier": "C", "perf_score": 410, "work_score": 390},
    "B450": {"socket": "AM4", "default_ddr": "DDR4", "pcie_gen": 3, "m2_slots": 1, "ram_slots": 4, "vrm_tier": "C", "perf_score": 430, "work_score": 410},
    "Z890": {"socket": "LGA1851", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 4, "ram_slots": 4, "vrm_tier": "S", "perf_score": 930, "work_score": 940},
    "B860": {"socket": "LGA1851", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 3, "ram_slots": 4, "vrm_tier": "A", "perf_score": 780, "work_score": 780},
    "Z790": {"socket": "LGA1700", "default_ddr": "DDR5", "pcie_gen": 5, "m2_slots": 4, "ram_slots": 4, "vrm_tier": "S", "perf_score": 870, "work_score": 880},
    "B760": {"socket": "LGA1700", "default_ddr": "DDR5", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 4, "vrm_tier": "B", "perf_score": 680, "work_score": 670},
    "H610": {"socket": "LGA1700", "default_ddr": "DDR4", "pcie_gen": 4, "m2_slots": 1, "ram_slots": 2, "vrm_tier": "C", "perf_score": 420, "work_score": 400},
    "B660": {"socket": "LGA1700", "default_ddr": "DDR4", "pcie_gen": 4, "m2_slots": 2, "ram_slots": 4, "vrm_tier": "B", "perf_score": 600, "work_score": 590},
}


def strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", str(text))
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def detect_brand(title: str, vendor: str = "") -> str:
    hay = f" {vendor} {title} ".lower()
    for needle, canonical in KNOWN_BRANDS:
        if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", hay):
            return canonical
    if vendor:
        clean_v = vendor.strip()
        if clean_v and clean_v.lower() not in ("generic", "default", "store"):
            return clean_v.title()[:24]
    return "Generic"


def detect_color(title: str) -> str:
    low = title.lower()
    if any(k in low for k in ["white", "snow", "ice", "aero", "glacial", "polar", "frost"]):
        return "white"
    if any(k in low for k in ["wood", "walnut", "north", "oak"]):
        return "wood"
    if any(k in low for k in ["silver", "titanium", "platinum"]):
        return "silver"
    if any(k in low for k in ["pink", "sakura", "rose"]):
        return "pink"
    if any(k in low for k in ["grey", "gray", "gunmetal", "stealth gray"]):
        return "grey"
    return "black"


def detect_rgb(title: str) -> bool:
    low = title.lower()
    return any(k in low for k in ["argb", "a-rgb", "rgb", "aura", "mystic light", "icue", "trident z5 neo rgb", "prism"])


def detect_sff(title: str, category: str) -> bool:
    low = title.lower()
    if category == "motherboard":
        return bool(re.search(r"\b(mini[- ]?itx|itx)\b", low)) or bool(re.search(r"[a-z]\d{3}i\b", low))
    if category == "psu":
        return bool(re.search(r"\b(sfx-l|sfx)\b", low))
    if category == "case":
        return any(k in low for k in ["itx", "sff", "nr200", "terra", "a4-h2o", "formd", "ridge", "meshlicious", "ch160", "h1"])
    return any(k in low for k in ["sff", "low profile", "low-profile", "itx", "compact", "aero"])


def detect_category(title: str, category_hint: str = "") -> Optional[str]:
    clean = strip_html(title)
    low = f" {clean.lower()} "

    # 1. Reject pre-built desktops, mini PCs, and all-in-one desktop PCs FIRST
    if is_prebuilt_desktop(clean):
        return None

    # 2. Detect laptops/notebooks FIRST before desktop GPU/CPU/RAM rules or noisy store collection hints
    if is_laptop_title(clean, category_hint=category_hint):
        return "laptop"

    if any(b in low for b in NON_PART_BLACKLIST):
        # Allow legitimate categories when explicitly requested as monitor/keyboard/etc.
        if not (category_hint in ("monitor", "keyboard", "mouse", "headset") and "cable" not in low and "stand" not in low):
            return None

    hint = (category_hint or "").lower().strip()
    hint_map = {
        "laptop": "laptop",
        "laptops": "laptop",
        "notebook": "laptop",
        "notebooks": "laptop",
        "cpu": "cpu",
        "processor": "cpu",
        "processors": "cpu",
        "gpu": "gpu",
        "video-card": "gpu",
        "graphics-card": "gpu",
        "graphic-card": "gpu",
        "graphics": "gpu",
        "motherboard": "motherboard",
        "motherboards": "motherboard",
        "ram": "ram",
        "memory": "ram",
        "ssd": "storage",
        "hdd": "storage",
        "storage": "storage",
        "internal-hard-drive": "storage",
        "psu": "psu",
        "power-supply": "psu",
        "power-supply-unit": "psu",
        "smps": "psu",
        "case": "case",
        "cabinet": "case",
        "pc-cabinet": "case",
        "chassis": "case",
        "cooler": "cooler",
        "cpu-cooler": "cooler",
        "aio": "cooler",
        "monitor": "monitor",
        "monitors": "monitor",
        "keyboard": "keyboard",
        "keyboards": "keyboard",
        "mouse": "mouse",
        "mice": "mouse",
        "headset": "headset",
        "headphones": "headset",
    }
    if hint in hint_map:
        return hint_map[hint]

    # Heuristic classification from title
    if re.search(r"\b(geforce|rtx|radeon|rx\s?\d{4}|intel arc|arc\s+[ab]\d{3})\b", low) and "motherboard" not in low:
        return "gpu"
    if re.search(r"\b(ryzen\s+[3579]|core\s+i[3579]|core\s+ultra\s+[579]|threadripper)\b", low) and not re.search(r"\b(b650|x870|z790|b760|b550|z890|a620|h610)\b", low):
        return "cpu"
    if re.search(r"\b(x870e?|x670e?|b850|b840|b650e?|a620|x570|b550|a520|b450|z890|b860|z790|b760|b660|h610|motherboard)\b", low):
        return "motherboard"
    if re.search(r"\b(ddr4|ddr5)\b", low) and re.search(r"\b(\d{1,3}\s?gb|2x\d+|1x\d+|mt/s|mhz|cl\d{2})\b", low):
        return "ram"
    if re.search(r"\b(nvme|m\.2|sata ssd|solid state|internal ssd|hdd|hard drive)\b", low):
        return "storage"
    if re.search(r"\b(80\+|80 plus|power supply|smps|atx 3\.[01]|sfx)\b", low) and re.search(r"\b\d{3,4}\s?w\b", low):
        return "psu"
    if re.search(r"\b(liquid cooler|aio|cpu cooler|air cooler|240mm|280mm|360mm|420mm|peerless assassin|phantom spirit|ak620|ak400|ag400|nh-d15)\b", low):
        return "cooler"
    if re.search(r"\b(mid tower|full tower|pc cabinet|cabinet|chassis|atx case|itx case|airflow case)\b", low):
        return "case"
    if re.search(r"\b(monitor|oled|qd-oled|ips|va)\b", low) and re.search(r"\b(hz|1080p|1440p|2160p|4k|inch|\")\b", low):
        return "monitor"
    if re.search(r"\b(mechanical keyboard|gaming keyboard|keyboard|tkl|65%|75%)\b", low):
        return "keyboard"
    if re.search(r"\b(gaming mouse|wireless mouse|superlight|viper|deathadder)\b", low):
        return "mouse"
    if re.search(r"\b(gaming headset|headset|headphone|headphones)\b", low):
        return "headset"
    return None


def make_model_key(category: str, name: str, brand: str = "") -> str:
    low = name.lower()
    # Strip marketing fluff for reliable cross-store deduplication
    noise = [
        r"\b(desktop|processor|cpu|graphics card|graphic card|video card|gaming|with|for|pc|new|edition|boxed|tray|india|warranty|3 years|5 years|10 years|official|gen|series|unlocked|oem|retail|bulk|free shipping|in stock|black|white)\b",
        r"\b\d+\s*cores?\b",
        r"\b\d+\s*threads?\b",
        r"\b\d+\s*mb\s*cache\b",
        r"\bup\s*to\s*\d+(\.\d+)?\s*ghz\b",
        r"[^a-z0-9\s\-]",
    ]
    cleaned = low
    # Keep color for cases/gpus/ram so white variants remain distinct
    if category in ("gpu", "case", "ram", "motherboard", "cooler"):
        noise[0] = r"\b(desktop|processor|cpu|graphics card|graphic card|video card|gaming|with|for|pc|new|edition|boxed|tray|india|warranty|3 years|5 years|10 years|official|unlocked|oem|retail|bulk|free shipping|in stock)\b"
    for pat in noise:
        cleaned = re.sub(pat, " ", cleaned)
    tokens = [t for t in cleaned.split() if len(t) > 0]
    # Keep canonical CPU/GPU model key super tight
    if category == "cpu":
        for pat, _ in CPU_SPECS_DB:
            m = re.search(pat, low)
            if m:
                b = "amd" if "ryzen" in low or m.group(0)[0] in "5789" else "intel"
                return f"cpu:{b}-{re.sub(r'[^a-z0-9]', '', m.group(0))}"
    slug = "-".join(tokens[:7])
    slug = re.sub(r"-+", "-", slug).strip("-")
    if not slug:
        slug = re.sub(r"[^a-z0-9]+", "-", low).strip("-")[:40]
    return f"{category}:{slug}"


def parse_product(
    title: str,
    description: str = "",
    category_hint: str = "",
    vendor: str = "",
    price_usd: float = 0.0,
    image_url: str = "",
    source: str = "live_sync",
) -> Optional[Dict[str, Any]]:
    """Parse raw product listing into normalized part dict for Database.upsert_part_and_offer."""
    clean_title = strip_html(title)
    if len(clean_title) < 5:
        return None

    category = detect_category(clean_title, category_hint)
    if not category:
        return None

    desc_clean = strip_html(description)[:600]
    low = clean_title.lower()
    brand = detect_brand(clean_title, vendor)
    color = detect_color(clean_title)
    has_rgb = detect_rgb(clean_title)
    sff = detect_sff(clean_title, category)

    specs: Dict[str, Any] = {}
    perf_score = 350.0
    work_score = 350.0
    tdp_watts = 0
    used_mult = 0.72

    if category == "cpu":
        matched = None
        for pat, data in CPU_SPECS_DB:
            if re.search(pat, low):
                matched = dict(data)
                break
        if matched:
            if re.search(r"\b\d{4,5}f\b|\b\d{3}kf\b", low):
                matched["igpu"] = False
            tdp_watts = int(matched.get("tdp_watts", 65))
            perf_score = float(matched.pop("perf_score", 600))
            work_score = float(matched.pop("work_score", 550))
            specs = matched
        else:
            socket = "AM5" if "am5" in low else ("AM4" if "am4" in low else ("LGA1851" if "ultra" in low else "LGA1700"))
            cores_m = re.search(r"(\d{1,2})\s*cores?", f"{low} {desc_clean.lower()}")
            cores = int(cores_m.group(1)) if cores_m else 6
            specs = {
                "socket": socket,
                "cores": cores,
                "threads": cores * 2,
                "boost_ghz": 4.8,
                "tdp_watts": 65,
                "max_power_w": 110,
                "ddr_support": ["DDR5"] if socket in ("AM5", "LGA1851") else ["DDR4"],
                "igpu": "f" not in low.split(),
                "included_cooler": cores <= 6,
                "pcie_gen": 5 if socket in ("AM5", "LGA1851") else 4,
            }
            tdp_watts = 65
            perf_score = min(850, 350 + cores * 28)
            work_score = min(850, 320 + cores * 32)
        used_mult = 0.74

    elif category == "gpu":
        matched = None
        for pat, data in GPU_SPECS_DB:
            if re.search(pat, low):
                matched = dict(data)
                break
        if matched:
            # Adjust VRAM if explicitly stated in title (e.g., 4060 Ti 16GB vs 8GB, 5060 Ti 8GB vs 16GB)
            vram_m = re.search(r"\b(6|8|10|12|16|20|24|32)\s*gb\b", low)
            if vram_m:
                matched["vram_gb"] = int(vram_m.group(1))
            # Adjust length heuristics by shroud type
            if any(k in low for k in ["dual", "twin", "2x", "pulse", "windforce 2", "solo", "compact"]):
                matched["length_mm"] = max(200, matched["length_mm"] - 40)
            elif any(k in low for k in ["trio", "strix", "suprim", "aorus master", "nitro+", "taichi", "astral", "vulcan"]):
                matched["length_mm"] = min(360, matched["length_mm"] + 20)
            tdp_watts = int(matched.get("tdp_watts", 200))
            perf_score = float(matched.pop("perf_score", 400))
            work_score = float(matched.pop("work_score", 380))
            specs = matched
        else:
            vram_m = re.search(r"\b(4|6|8|10|12|16|20|24|32)\s*gb\b", low)
            vram = int(vram_m.group(1)) if vram_m else 8
            specs = {
                "chipset": brand + " GPU",
                "vram_gb": vram,
                "tdp_watts": 180,
                "transient_spike_w": 290,
                "length_mm": 260,
                "slots": 2.2,
                "power_connector": "1x8-pin",
                "pcie_gen": 4,
                "pcie_lanes": 16,
                "cuda_ai_score": vram * 25,
                "rt_score": 250,
                "bandwidth_gbps": vram * 36,
                "vendor_arch": "nvidia_40" if "nvidia" in low or "rtx" in low else "amd_7000",
            }
            tdp_watts = 180
            perf_score = min(650, max(200, price_usd * 0.75)) if price_usd else 320
            work_score = perf_score * 0.9
        used_mult = 0.68

    elif category == "motherboard":
        chipset = "B650"
        for cs in sorted(CHIPSET_MAP.keys(), key=len, reverse=True):
            if re.search(rf"(?<![a-z0-9]){cs.lower()}(?![a-z0-9])", low):
                chipset = cs
                break
        info = CHIPSET_MAP[chipset]
        ddr_type = info["default_ddr"]
        if re.search(r"\b(ddr4|d4)\b", low):
            ddr_type = "DDR4"
        elif re.search(r"\b(ddr5|d5)\b", low):
            ddr_type = "DDR5"
        if re.search(r"\b(mini[- ]?itx|itx)\b", low) or re.search(rf"{chipset.lower()}i\b", low):
            ff = "ITX"
            ram_slots = 2
            m2_slots = min(2, info["m2_slots"])
        elif re.search(r"\b(e-atx|eatx)\b", low):
            ff = "E-ATX"
            ram_slots = 4
            m2_slots = info["m2_slots"]
        elif re.search(r"\b(micro[- ]?atx|matx|m-atx)\b", low) or re.search(rf"{chipset.lower()}m\b", low):
            ff = "mATX"
            ram_slots = info["ram_slots"]
            m2_slots = min(3, info["m2_slots"])
        else:
            ff = "ATX"
            ram_slots = info["ram_slots"]
            m2_slots = info["m2_slots"]
        wifi = "Wi-Fi 7" if "wifi 7" in low or "wifi7" in low else ("Wi-Fi 6E" if "6e" in low else ("Wi-Fi 6" if "wifi" in low or "ax" in low else "No"))
        specs = {
            "socket": info["socket"],
            "chipset": chipset,
            "ddr_type": ddr_type,
            "form_factor": ff,
            "ram_slots": ram_slots,
            "m2_slots": m2_slots,
            "pcie_gen": info["pcie_gen"],
            "wifi": wifi,
            "bios_flashback": info["vrm_tier"] in ("S", "A") or "flashback" in low or "q-flash" in low,
            "vrm_tier": info["vrm_tier"],
        }
        tdp_watts = 35
        perf_score = float(info["perf_score"])
        work_score = float(info["work_score"])
        used_mult = 0.70

    elif category == "ram":
        ddr_type = "DDR5" if "ddr5" in low else "DDR4"
        kit_m = re.search(r"(\d)\s*[x×]\s*(\d{1,2})\s*gb", low)
        if kit_m:
            sticks = int(kit_m.group(1))
            per_stick = int(kit_m.group(2))
            capacity_gb = sticks * per_stick
        else:
            cap_m = re.search(r"\b(8|16|24|32|48|64|96|128)\s*gb\b", low)
            capacity_gb = int(cap_m.group(1)) if cap_m else (32 if ddr_type == "DDR5" else 16)
            sticks = 2 if capacity_gb >= 16 and "single" not in low and "1x" not in low else 1
        speed_m = re.search(r"\b(2666|3000|3200|3600|4000|4800|5200|5600|6000|6200|6400|6600|6800|7200|7600|8000)\b", low)
        speed_mts = int(speed_m.group(1)) if speed_m else (6000 if ddr_type == "DDR5" else 3200)
        cl_m = re.search(r"\bcl?\s*(14|16|18|22|28|30|32|34|36|38|40|42|46)\b", low)
        cl = int(cl_m.group(1)) if cl_m else (30 if ddr_type == "DDR5" else 16)
        height_mm = 44 if (has_rgb or "dominator" in low or "trident" in low or "vengeance rgb" in low) else 33
        specs = {
            "ddr_type": ddr_type,
            "capacity_gb": capacity_gb,
            "sticks": sticks,
            "speed_mts": speed_mts,
            "cl": cl,
            "height_mm": height_mm,
            "expo_xmp": "EXPO/XMP" if "expo" in low else ("XMP" if ddr_type == "DDR4" else "EXPO/XMP"),
        }
        tdp_watts = 5 * sticks
        perf_score = min(980, (capacity_gb * 9) + (speed_mts / 20) + (40 - cl) * 6)
        work_score = min(990, (capacity_gb * 14) + (speed_mts / 25))
        used_mult = 0.72

    elif category == "storage":
        tb_m = re.search(r"\b(1|2|4|8|12|16|20)\s*tb\b", low)
        gb_m = re.search(r"\b(240|250|256|480|500|512|1000|1024|2000|4000)\s*gb\b", low)
        if tb_m:
            capacity_gb = int(tb_m.group(1)) * 1000
        elif gb_m:
            capacity_gb = int(gb_m.group(1))
        else:
            capacity_gb = 1000
        if "gen5" in low or "gen 5" in low or "pcie 5" in low or "pcie5" in low:
            iface, ff, read_mb = "NVMe Gen5", "M.2 2280", 12000
        elif "nvme" in low or "m.2" in low or "pcie" in low:
            if "gen3" in low or "gen 3" in low or "pcie 3" in low:
                iface, ff, read_mb = "NVMe Gen3", "M.2 2280", 3500
            else:
                iface, ff, read_mb = "NVMe Gen4", "M.2 2280", 6500
        elif "hdd" in low or "7200rpm" in low or "5400rpm" in low or "barracuda" in low:
            iface, ff, read_mb = "HDD", '3.5"', 200
        else:
            iface, ff, read_mb = "SATA SSD", '2.5"', 550
        dram = any(k in low for k in ["990 pro", "980 pro", "sn850x", "kc3000", "fury renegade", "t500", "t705", "p41", "s70 blade", "firecuda"])
        specs = {
            "capacity_gb": capacity_gb,
            "interface": iface,
            "form_factor": ff,
            "read_mb_s": read_mb,
            "dram_cache": dram,
        }
        tdp_watts = 6 if "NVMe" in iface else 8
        perf_score = min(990, (read_mb / 14) + min(capacity_gb, 4000) / 16)
        work_score = min(995, (read_mb / 13) + min(capacity_gb, 4000) / 12 + (80 if dram else 0))
        used_mult = 0.65

    elif category == "psu":
        w_m = re.search(r"\b(450|500|550|600|650|700|750|800|850|1000|1050|1200|1300|1500|1600)\s*w\b", low)
        wattage = int(w_m.group(1)) if w_m else 650
        if "titanium" in low:
            eff, tier = "80+ Titanium", "S"
        elif "platinum" in low:
            eff, tier = "80+ Platinum", "S"
        elif "gold" in low:
            eff, tier = "80+ Gold", "A" if wattage >= 750 else "B"
        elif "bronze" in low:
            eff, tier = "80+ Bronze", "C"
        else:
            eff, tier = "80+ White", "C"
        mod = "Full" if "fully modular" in low or "full modular" in low or "modular" in low else ("Semi" if "semi" in low else "Non")
        atx_v = "3.1" if "3.1" in low else ("3.0" if "3.0" in low else "2.x")
        has_12vhpwr = atx_v in ("3.0", "3.1") or "12vhpwr" in low or "12v-2x6" in low or "pcie 5" in low
        ff = "SFX-L" if "sfx-l" in low else ("SFX" if "sfx" in low else "ATX")
        specs = {
            "wattage": wattage,
            "efficiency": eff,
            "modularity": mod,
            "atx_version": atx_v,
            "has_12vhpwr": has_12vhpwr,
            "form_factor": ff,
            "tier": tier,
        }
        tdp_watts = 0
        perf_score = min(980, wattage * 0.48 + (180 if tier == "S" else 120 if tier == "A" else 60) + (80 if has_12vhpwr else 0))
        work_score = perf_score
        used_mult = 0.72

    elif category == "case":
        if sff:
            ffs = ["ITX"]
            max_gpu, max_cooler, rads, psu_ff, airflow = 325, 150, ["240", "280"], "SFX", 7
        elif "matx" in low or "micro" in low or "mini tower" in low:
            ffs = ["mATX", "ITX"]
            max_gpu, max_cooler, rads, psu_ff, airflow = 350, 160, ["240", "280"], "ATX", 7
        elif "full tower" in low:
            ffs = ["E-ATX", "ATX", "mATX", "ITX"]
            max_gpu, max_cooler, rads, psu_ff, airflow = 430, 185, ["420", "360", "280", "240"], "ATX", 9
        else:
            ffs = ["ATX", "mATX", "ITX"]
            max_gpu, max_cooler, rads, psu_ff, airflow = 390, 170, ["360", "280", "240"], "ATX", 8
        specs = {
            "form_factors": ffs,
            "max_gpu_mm": max_gpu,
            "max_cooler_mm": max_cooler,
            "rad_support": rads,
            "psu_form_factor": psu_ff,
            "airflow_score": airflow,
            "included_fans": 3 if airflow >= 8 else 2,
            "panel_type": "Tempered Glass",
        }
        tdp_watts = 0
        perf_score = airflow * 85 + len(rads) * 40
        work_score = perf_score
        used_mult = 0.70

    elif category == "cooler":
        is_aio = any(k in low for k in ["aio", "liquid", "water", "kraken", "arctic liquid", "240", "280", "360", "420"])
        if is_aio:
            rad_m = re.search(r"\b(120|240|280|360|420)\b", low)
            rad = int(rad_m.group(1)) if rad_m else 240
            tdp_cap = 320 if rad >= 360 else (270 if rad >= 280 else (230 if rad >= 240 else 150))
            specs = {
                "type": "AIO",
                "rad_size_mm": rad,
                "height_mm": 0,
                "ram_clearance_mm": 99,
                "tdp_capacity_w": tdp_cap,
                "sockets": ["AM5", "AM4", "LGA1851", "LGA1700"],
                "noise_dba": 29 if rad >= 360 else 31,
            }
            perf_score = min(980, tdp_cap * 2.8)
        else:
            dual = any(k in low for k in ["dual", "d15", "ak620", "ag620", "peerless", "phantom spirit", "assassin iv", "pa120", "ps120"])
            lp = "low profile" in low or "l9a" in low or "l9i" in low
            height = 47 if lp else (160 if dual else 154)
            tdp_cap = 110 if lp else (250 if dual else 185)
            specs = {
                "type": "Air",
                "rad_size_mm": 0,
                "height_mm": height,
                "ram_clearance_mm": 38 if dual else 99,
                "tdp_capacity_w": tdp_cap,
                "sockets": ["AM5", "AM4", "LGA1851", "LGA1700"],
                "noise_dba": 26 if dual else 29,
            }
            perf_score = min(900, tdp_cap * 2.9)
        work_score = perf_score
        tdp_watts = 8 if is_aio else 4
        used_mult = 0.65

    elif category == "monitor":
        size_m = re.search(r"\b(24|24\.5|25|27|28|31\.5|32|34|38|42|45|49)\s*(?:inch|\"|in\b)", low)
        size = float(size_m.group(1)) if size_m else 27.0
        res = "4K" if any(k in low for k in ["4k", "uhd", "2160p", "3840"]) else ("Ultrawide 1440p" if "3440" in low or "uwqhd" in low or "ultrawide" in low else ("1440p" if any(k in low for k in ["1440p", "qhd", "wqhd", "2k"]) else "1080p"))
        hz_m = re.search(r"\b(60|75|100|120|144|160|165|170|180|240|260|280|360|480)\s*hz\b", low)
        hz = int(hz_m.group(1)) if hz_m else 165
        panel = "QD-OLED" if "qd-oled" in low else ("OLED" if "oled" in low else ("Mini-LED" if "mini-led" in low or "miniled" in low else ("VA" if re.search(r"\bva\b", low) else "IPS")))
        specs = {
            "size_inches": size,
            "resolution": res,
            "refresh_hz": hz,
            "panel": panel,
            "adaptive_sync": "G-Sync/FreeSync",
        }
        res_bonus = 350 if res == "4K" else (240 if "1440p" in res else 120)
        panel_bonus = 220 if "OLED" in panel else (150 if panel == "Mini-LED" else 80)
        perf_score = min(1000, res_bonus + panel_bonus + hz * 1.1)
        work_score = min(1000, res_bonus + panel_bonus + size * 6)
        used_mult = 0.72

    elif category == "keyboard":
        layout = "60%" if "60%" in low else ("65%" if "65%" in low else ("75%" if "75%" in low else ("TKL" if "tkl" in low or "tenkeyless" in low else "Full")))
        wireless = "wireless" in low or "bluetooth" in low or "2.4g" in low or "tri-mode" in low
        specs = {"layout": layout, "switches": "Mechanical", "wireless": wireless, "hot_swap": "hot" in low}
        perf_score = 550 + (150 if wireless else 0)
        work_score = perf_score
        used_mult = 0.65

    elif category == "mouse":
        wt_m = re.search(r"\b(\d{2,3})\s*g\b", low)
        weight = int(wt_m.group(1)) if wt_m else 65
        wireless = "wireless" in low or "lightspeed" in low or "hyperspeed" in low
        specs = {"weight_g": weight, "dpi": 26000, "wireless": wireless, "sensor": "Optical Flagship"}
        perf_score = min(980, 750 - max(0, weight - 45) * 3 + (150 if wireless else 0))
        work_score = perf_score
        used_mult = 0.65

    elif category == "headset":
        wireless = "wireless" in low or "bluetooth" in low or "lightspeed" in low
        specs = {"driver_mm": 50, "wireless": wireless, "mic": "Detachable/Boom", "surround": "Spatial/Stereo"}
        perf_score = 580 + (180 if wireless else 0)
        work_score = perf_score
        used_mult = 0.60

    elif category == "laptop":
        specs, perf_score, work_score, tdp_watts = parse_laptop_specs(clean_title, desc_clean)
        used_mult = 0.68

    model_key = make_model_key(category, clean_title, brand)

    return {
        "category": category,
        "name": clean_title[:120],
        "brand": brand,
        "model_key": model_key,
        "specs": specs,
        "perf_score": round(perf_score, 1),
        "work_score": round(work_score, 1),
        "tdp_watts": tdp_watts,
        "color": color,
        "has_rgb": has_rgb,
        "sff_friendly": sff,
        "image_url": image_url or "",
        "release_year": 2025,
        "used_multiplier": used_mult,
        "source": source,
    }


def parse_laptop_specs(title: str, description: str = "") -> Tuple[Dict[str, Any], float, float, int]:
    """Parse structured specs and baseline scores from a laptop listing title/description."""
    text = f"{strip_html(title)} {strip_html(description)}".strip()
    low = text.lower()

    # 1. CPU extraction
    cpu_label = ""
    cpu_patterns = [
        (r"\b(intel\s+)?core\s+ultra\s+[579]\s+\d{3}[a-z]{0,2}\b", lambda m: re.sub(r"\s+", " ", m.group(0)).title().replace("Intel ", "Intel ")),
        (r"\b(?:intel\s+)?core\s+(i[3579])[-\s]+(\d{4,5}[a-z]{0,2})\b", lambda m: f"Intel Core {m.group(1).lower()}-{m.group(2).upper()}"),
        (r"\b(i[3579])[-\s]+(\d{4,5}[a-z]{1,2})\b", lambda m: f"Intel Core {m.group(1).lower()}-{m.group(2).upper()}"),
        (r"\b(?:intel\s+)?core\s+([3579])\s+(\d{3}[a-z]{1,2})\b", lambda m: f"Intel Core {m.group(1)} {m.group(2).upper()}"),
        (r"\b(?:amd\s+)?ryzen\s+ai\s+([579])\s+(?:max\+?\s+)?(\d{3}[a-z]*)\b", lambda m: f"AMD Ryzen AI {m.group(1)} {m.group(2).upper()}"),
        (r"\b(?:amd\s+)?ryzen[\-\s]+(?:r)?([3579])[-\s]+(\d{3,4}[a-z]{0,2})\b", lambda m: f"AMD Ryzen {m.group(1)} {m.group(2).upper()}"),
        (r"\b(?:amd\s+)?ryzen[\-\s]+([3579])\b", lambda m: f"AMD Ryzen {m.group(1)}"),
        (r"\bapple\s+(m[1-5](?:\s+(?:pro|max|ultra))?)\b", lambda m: f"Apple {m.group(1).upper()}"),
        (r"\bsnapdragon\s+x(?:\s+(?:elite|plus))?(?:\s+x1[a-z0-9\-]+)?\b", lambda m: re.sub(r"\s+", " ", m.group(0)).title()),
    ]
    for pat, fmt in cpu_patterns:
        m = re.search(pat, low)
        if m:
            cpu_label = fmt(m)
            break

    # 2. GPU extraction
    gpu_label = ""
    vram_gb = 0
    gpu_m = re.search(
        r"\b(rtx\s*\d{4}(?:\s*(?:ti|super))?|gtx\s*\d{4}(?:\s*(?:ti|super))?|rx\s*\d{4}[msx]?t?|arc\s+[ab]?\d{3}m?)\b",
        low,
    )
    if gpu_m:
        chip = re.sub(r"\s+", " ", gpu_m.group(1).upper()).replace("TI", "Ti").replace("SUPER", "Super")
        gpu_label = f"{chip} Laptop"
        # Look for VRAM near GPU token (e.g. "RTX 5060 8GB" or "RTX 3050 6 GB")
        after_gpu = low[gpu_m.end() : gpu_m.end() + 28]
        vm = re.search(r"\b(4|6|8|12|16|24)\s*gb\b", after_gpu)
        if vm:
            vram_gb = int(vm.group(1))
    elif "radeon graphics" in low or "radeon" in low:
        gpu_label = "AMD Radeon Integrated"
    elif "iris xe" in low:
        gpu_label = "Intel Iris Xe"
    elif "intel arc" in low:
        gpu_label = "Intel Arc Integrated"
    elif "apple m" in low or "macbook" in low:
        gpu_label = "Apple Integrated GPU"
    elif "intel" in low:
        gpu_label = "Intel Integrated Graphics"
    elif "snapdragon" in low:
        gpu_label = "Qualcomm Adreno"

    # 3. RAM GB extraction (strip GPU VRAM token first so "RTX 5060 8GB" doesn't get misread as RAM)
    low_no_vram = re.sub(
        r"\b(?:rtx|gtx|rx|geforce|radeon)\s*\d{4}(?:\s*(?:ti|super|xt))?\s*(?:laptop\s*)?(?:4|6|8|12|16|24)\s*gb(?:\s*gddr\d+x?)?",
        " ",
        low,
    )
    ram_gb = 0
    ram_m = re.search(
        r"\b(8|12|16|24|32|48|64|96|128)\s*gb\s*(?:(?:lp)?ddr[45]x?(?:\s*ram)?|ram|unified\s+memory|memory)\b",
        low_no_vram,
    )
    if ram_m:
        ram_gb = int(ram_m.group(1))
    else:
        # Fallback: standalone 8/12/16/24/32/64GB before SSD/storage mention
        ram_m2 = re.search(r"\b(8|12|16|24|32|48|64)\s*gb\b", low_no_vram)
        if ram_m2:
            ram_gb = int(ram_m2.group(1))
    ram_gb = ram_gb or 16

    ram_type = (
        "LPDDR5X" if "lpddr5x" in low
        else "LPDDR5" if "lpddr5" in low
        else "DDR5" if "ddr5" in low
        else "DDR4" if "ddr4" in low
        else ""
    )

    # 4. Storage GB extraction
    storage_gb = 0
    tb_m = re.search(r"\b(1|2|4)\s*tb\b", low)
    ssd_gb_m = re.search(r"\b(128|256|512|1000|1024)\s*gb(?:\s*(?:nvme|pcie|gen\s*\d|m\.2)?\s*ssd)?\b", low)
    if tb_m:
        storage_gb = int(tb_m.group(1)) * 1000
    elif ssd_gb_m:
        storage_gb = int(ssd_gb_m.group(1))
        if storage_gb == 1024:
            storage_gb = 1000
    storage_gb = storage_gb or 512

    # 5. Screen size (inches) & refresh rate (Hz)
    screen_size = 0.0
    sz_m = _LAPTOP_SCREEN_SIZE_RE.search(low)
    if sz_m:
        screen_size = float(sz_m.group(1))
    else:
        # Infer from common model numbers like "Vivobook 16", "LOQ 15", "G14", "A15", "Thin 15"
        mod_sz = re.search(r"\b(?:vivobook|zenbook|omen|nitro|legion|helios|katana|cyborg|stealth|raider|thin|bravo|alpha|swift|aspire|loq)\s*(?:pro\s*|neo\s*|slim\s*|v\s*)?(13|14|15|16|17|18)\b", low)
        if mod_sz:
            val = int(mod_sz.group(1))
            screen_size = 15.6 if val == 15 else (17.3 if val == 17 else float(val))
        else:
            code_sz = re.search(r"\b[gaf](14|15|16|17|18)\b", low)
            if code_sz:
                val = int(code_sz.group(1))
                screen_size = 15.6 if val == 15 else (17.3 if val == 17 else float(val))
    screen_size = screen_size or 15.6

    hz_m = re.search(r"\b(60|90|120|144|165|180|240|300|360)\s*hz\b", low)
    refresh_rate = int(hz_m.group(1)) if hz_m else (144 if any(k in low for k in ("rtx", "gaming", "legion", "loq", "nitro", "predator", "omen", "victus", "strix", "tuf", "katana")) else 60)

    panel = (
        "OLED" if "oled" in low
        else "Mini-LED" if "mini-led" in low or "miniled" in low
        else "IPS" if "ips" in low
        else "FHD"
    )
    os_name = "macOS" if "macbook" in low or "macos" in low else ("Windows 11" if re.search(r"\b(win\s*11|windows\s*11)\b", low) else "Windows")

    # Baseline laptop scoring (gaming_score & productivity_score)
    gpu_low = gpu_label.lower()
    gpu_score = 135.0
    laptop_gpu_tiers = [
        ("5090", 880, 175),
        ("5080", 770, 150),
        ("5070 ti", 660, 140),
        ("5070", 575, 115),
        ("5060", 470, 115),
        ("5050", 375, 100),
        ("4090", 780, 175),
        ("4080", 690, 150),
        ("4070", 535, 115),
        ("4060", 440, 115),
        ("4050", 330, 95),
        ("3080", 520, 150),
        ("3070", 440, 130),
        ("3060", 350, 115),
        ("3050", 245, 75),
        ("2050", 190, 55),
        ("7700s", 430, 100),
        ("7600s", 365, 95),
    ]
    tdp_w = 45
    for tok, sc, tdp_est in laptop_gpu_tiers:
        if tok in gpu_low:
            gpu_score = float(sc)
            tdp_w = tdp_est
            break

    cpu_low = cpu_label.lower()
    cpu_score = 420.0
    if any(k in cpu_low for k in ("i9", "ultra 9", "ryzen 9", "ryzen ai 9", "m4 max", "m3 max")):
        cpu_score = 840.0
    elif any(k in cpu_low for k in ("i7", "ultra 7", "ryzen 7", "ryzen ai 7", "m4 pro", "m3 pro")):
        cpu_score = 720.0
    elif any(k in cpu_low for k in ("i5", "ultra 5", "ryzen 5", "ryzen ai 5", "m4", "m3", "m2")):
        cpu_score = 590.0
    elif any(k in cpu_low for k in ("i3", "core 3", "ryzen 3", "snapdragon")):
        cpu_score = 420.0
    if "hx" in cpu_low:
        cpu_score = min(920.0, cpu_score + 75.0)
        tdp_w = max(tdp_w, 120)
    elif re.search(r"\b\d{4}h[s]?\b", cpu_low):
        cpu_score = min(880.0, cpu_score + 40.0)
        tdp_w = max(tdp_w, 75)

    ram_bonus = min(80.0, max(0.0, (ram_gb - 8) * 2.5))
    storage_bonus = 35.0 if storage_gb >= 1000 else 10.0
    hz_bonus = 30.0 if refresh_rate >= 165 else (18.0 if refresh_rate >= 120 else 0.0)

    perf_score = round(min(960.0, gpu_score * 0.72 + cpu_score * 0.22 + ram_bonus * 0.5 + hz_bonus), 1)
    work_score = round(min(970.0, cpu_score * 0.60 + gpu_score * 0.25 + ram_bonus + storage_bonus), 1)

    specs: Dict[str, Any] = {
        "cpu": cpu_label or "Unknown CPU",
        "gpu": gpu_label or "Integrated Graphics",
        "ram_gb": ram_gb,
        "storage_gb": storage_gb,
        "screen_size": screen_size,
        "refresh_rate": refresh_rate,
        "panel": panel,
        "os": os_name,
    }
    if ram_type:
        specs["ram_type"] = ram_type
    if vram_gb > 0:
        specs["vram_gb"] = vram_gb

    return specs, perf_score, work_score, tdp_w


def infer_missing_specs(part: Dict[str, Any]) -> Dict[str, Any]:
    """Return a non-destructive copy of `part` with missing specs/scores inferred from its title."""
    if not isinstance(part, dict):
        return {}
    out = dict(part)
    specs = dict(out.get("specs") or {})
    name = str(out.get("name") or "")
    category = str(out.get("category") or "").lower()
    brand = str(out.get("brand") or "")

    if name:
        parsed = parse_product(title=name, category_hint=category, vendor=brand, source=str(out.get("source") or "live_sync"))
        if parsed and (not category or parsed.get("category") == category):
            for k, v in (parsed.get("specs") or {}).items():
                if k not in specs or specs[k] in (None, "", 0, []):
                    if v not in (None, "", 0, []):
                        specs[k] = v
            if not out.get("perf_score") and parsed.get("perf_score"):
                out["perf_score"] = float(parsed["perf_score"])
            if not out.get("work_score") and parsed.get("work_score"):
                out["work_score"] = float(parsed["work_score"])
            if not out.get("tdp_watts") and parsed.get("tdp_watts"):
                out["tdp_watts"] = int(parsed["tdp_watts"])
            if (not out.get("color") or out.get("color") == "black") and parsed.get("color"):
                out["color"] = parsed["color"]

    # Keep canonical aliases synchronized (ram_type <-> ddr_type, tdp_w <-> tdp_watts)
    if specs.get("ddr_type") and not specs.get("ram_type"):
        specs["ram_type"] = specs["ddr_type"]
    elif specs.get("ram_type") and not specs.get("ddr_type") and category in ("motherboard", "ram"):
        specs["ddr_type"] = specs["ram_type"]

    tdp_val = int(out.get("tdp_watts") or specs.get("tdp_watts") or specs.get("tdp_w") or 0)
    if tdp_val > 0:
        out["tdp_watts"] = tdp_val
        specs.setdefault("tdp_watts", tdp_val)
        specs.setdefault("tdp_w", tdp_val)

    out["specs"] = specs
    return out
