"""Part normalization and MPN/fuzzy matching against existing RigForge catalog entries."""

from __future__ import annotations

import difflib
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from ..db import Database
from ..spec_parser import (
    CPU_SPECS_DB,
    is_laptop_title,
    is_prebuilt_desktop,
    make_model_key,
    parse_product,
    strip_html,
)
from .base import StoreListing

# Marketing/retailer noise tokens stripped during fuzzy comparison
_TITLE_NOISE_WORDS: Set[str] = {
    "desktop",
    "processor",
    "processors",
    "cpu",
    "graphics",
    "graphic",
    "card",
    "video",
    "gpu",
    "motherboard",
    "mainboard",
    "mobo",
    "memory",
    "ram",
    "kit",
    "module",
    "internal",
    "solid",
    "state",
    "drive",
    "power",
    "supply",
    "unit",
    "smps",
    "cabinet",
    "chassis",
    "case",
    "cooler",
    "cooling",
    "monitor",
    "display",
    "with",
    "for",
    "and",
    "the",
    "pc",
    "new",
    "edition",
    "boxed",
    "box",
    "tray",
    "oem",
    "retail",
    "bulk",
    "india",
    "warranty",
    "year",
    "years",
    "official",
    "unlocked",
    "series",
    "gen",
    "generation",
    "geforce",
    "radeon",
    "gddr6",
    "gddr6x",
    "gddr7",
    "free",
    "shipping",
    "stock",
    "in",
    "pcie",
    "pci",
    "express",
    "fully",
    "modular",
    "plus",
    "80",
    "80plus",
    "mid",
    "tower",
    "full",
}

# Common non-MPN hardware words that look alphanumeric (e.g. DDR5, AM5, 16GB, 6000MHZ)
_MPN_IGNORE_PATTERNS = (
    re.compile(r"^(?:DDR[345]|GDDR\dX?|AM[45]|LGA\d{4}|ATX|MATX|EATX|ITX|SFX|PCIE\d?)$"),
    re.compile(r"^(?:RTX|GTX|RX|ARC)\d{3,4}(?:TI|XT|XTX|GRE|SUPER)?$"),
    re.compile(r"^\d{1,4}(?:GB|TB|MB|MHZ|GHZ|HZ|MM|W|RPM|DB|DBA|MS|FPS|PIN|V)$"),
    re.compile(r"^(?:1X|2X|4X)\d{1,3}GB$"),
    re.compile(r"^(?:CL\d{2}|GEN[345]|WIFI\dE?|USB\d|HDMI\d|DP\d|M2|NVME|SATA)$"),
    re.compile(r"^(?:1080P|1440P|2160P|4K|8K|QHD|FHD|UHD|UWQHD)$"),
)

# Regex for extracting real manufacturer part numbers (MPNs) from titles/SKUs
_MPN_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9\-/])([A-Za-z0-9]{2,}(?:[\-/][A-Za-z0-9]{2,}){1,5}|[A-Za-z]{2,5}\d{3,}[A-Za-z0-9]{1,})(?![A-Za-z0-9\-/])"
)

_SPEC_MPN_KEYS = ("mpn", "part_number", "manufacturer_part_number", "model_number", "model_no", "model", "sku")


def normalize_mpn(code: str) -> str:
    """Canonicalize an MPN/SKU string for exact lookup."""
    return re.sub(r"[^A-Z0-9]+", "", str(code or "").upper())


def is_plausible_mpn(raw_code: str) -> bool:
    """Return True if a token resembles a real manufacturer part number rather than a generic spec."""
    cleaned = str(raw_code or "").strip().upper()
    compact = normalize_mpn(cleaned)
    if len(compact) < 6 or len(compact) > 32:
        return False
    if not (any(c.isdigit() for c in compact) and any(c.isalpha() for c in compact)):
        return False
    for pat in _MPN_IGNORE_PATTERNS:
        if pat.match(compact):
            return False
    # Reject generic AMD/Intel CPU model names alone (those are handled via CPU model keys)
    if re.match(r"^(?:RYZEN|CORE|INTEL|AMD)\d+[A-Z0-9]*$", compact):
        return False
    return True


def extract_mpns(
    title: str = "",
    sku: str = "",
    mpn: str = "",
    raw_specs: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Extract ordered unique plausible MPN codes from structured fields and product title."""
    found: List[str] = []
    seen: Set[str] = set()

    def _add(val: Any, strict: bool = False) -> None:
        if not val:
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _add(item, strict=strict)
            return
        s = str(val).strip().upper()
        if not s:
            return
        norm = normalize_mpn(s)
        if not norm or norm in seen:
            return
        if strict and not is_plausible_mpn(s):
            return
        if not strict and len(norm) < 4:
            return
        seen.add(norm)
        found.append(s)

    # Explicit MPN/SKU fields first
    _add(mpn, strict=False)
    if raw_specs:
        for key in _SPEC_MPN_KEYS:
            if key in raw_specs:
                _add(raw_specs[key], strict=(key == "model"))
        if "mpns" in raw_specs:
            _add(raw_specs["mpns"], strict=False)
    _add(sku, strict=True)

    # Parenthesized/bracketed MPNs in title, e.g. "(100-100001084WOF)" or "[MZ-V9P2T0BW]"
    clean_title = strip_html(title)
    for bracket_val in re.findall(r"[\(\[]([^\)\]]{5,36})[\)\]]", clean_title):
        for token in re.split(r"[\s,|]+", bracket_val.strip()):
            if is_plausible_mpn(token):
                _add(token, strict=True)

    # Standalone hyphenated/structured MPN tokens anywhere in the title
    for match in _MPN_CANDIDATE_RE.finditer(clean_title):
        tok = match.group(1)
        if ("-" in tok or len(normalize_mpn(tok)) >= 8) and is_plausible_mpn(tok):
            _add(tok, strict=True)

    return found


def normalize_part_title(title: str, category: str = "") -> str:
    """Normalize a hardware listing title for consistent cross-store fuzzy comparison."""
    text = strip_html(title).lower()
    # Normalize common unit & kit variations
    text = re.sub(r"(\d+)\s*[x×]\s*(\d+)\s*gb\b", r"\1x\2gb", text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*(gb|tb|mb|mhz|ghz|hz|mm|w)\b", r"\1\2", text)
    text = re.sub(r"\bddr([45])[\s\-]+(\d{4})\b", r"ddr\1 \2", text)
    text = re.sub(r"\bcl[\s\-]?(\d{2})\b", r"cl\1", text)
    text = re.sub(r"\bwi[\-\s]?fi\s*([567]e?)\b", r"wifi\1", text)
    text = re.sub(r"\bwi[\-\s]?fi\b", "wifi", text)
    text = re.sub(r"\b80\s*\+\s*", "80plus ", text)
    text = re.sub(r"\b\d+\s*cores?\b", " ", text)
    text = re.sub(r"\b\d+\s*threads?\b", " ", text)
    text = re.sub(r"\b\d+\s*mb\s*cache\b", " ", text)
    text = re.sub(r"\bup\s*to\s*\d+(?:\.\d+)?\s*ghz\b", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)

    tokens: List[str] = []
    for tok in text.split():
        if tok in _TITLE_NOISE_WORDS:
            continue
        if category == "cpu" and tok in ("black", "white"):
            continue
        tokens.append(tok)
    return " ".join(tokens)


def _extract_cpu_signature(text: str) -> str:
    low = text.lower()
    for pat, _ in CPU_SPECS_DB:
        m = re.search(pat, low)
        if m:
            return re.sub(r"[^a-z0-9]", "", m.group(0))
    # Fallback generic Intel/AMD SKU token (e.g., 14600kf, 9700x, 265kf)
    m = re.search(r"\b(\d{3,5}(?:x3d|xt|gt|kf|ks|k|x|f|g|u|h)?)\b", low)
    return m.group(1) if m else ""


def _normalize_color_bucket(color: str) -> str:
    c = str(color or "black").lower().strip()
    if c in ("white", "snow", "ice"):
        return "white"
    if c in ("wood", "walnut", "oak"):
        return "wood"
    if c in ("pink", "rose"):
        return "pink"
    return "dark"


@dataclass
class MatchResult:
    """Result of matching a scraped listing against existing parts in ``rigforge.db``."""

    matched: bool
    part_id: Optional[str]
    model_key: str
    confidence: float
    method: str  # "mpn", "store_sku", "model_key", "fuzzy", "new", "unparseable"
    normalized_part: Optional[Dict[str, Any]]
    matched_name: str = ""
    extracted_mpns: List[str] = field(default_factory=list)


@dataclass
class _CatalogEntry:
    part_id: str
    category: str
    name: str
    brand: str
    model_key: str
    canonical_model_key: str
    specs: Dict[str, Any]
    color: str
    has_rgb: bool
    norm_title: str
    tokens: Set[str]
    model_tokens: Set[str]
    cpu_sig: str


def _extract_model_tokens(tokens: Iterable[str]) -> Set[str]:
    """Tokens containing digits or distinctive series codes that carry high disambiguation weight."""
    out: Set[str] = set()
    for tok in tokens:
        if any(ch.isdigit() for ch in tok):
            out.add(tok)
    return out


class PartMatcher:
    """Matches scraped ``StoreListing`` objects to existing catalog parts in ``rigforge.db``.

    Matching pipeline (ordered by precision):
    1. Exact MPN match (against indexed ``specs.mpn`` / ``specs.mpns`` / non-synthetic offer SKUs)
    2. Exact same-store ``(store_id, sku)`` match
    3. Exact ``model_key`` or ``spec_parser.make_model_key`` match
    4. Spec-gated fuzzy matching (strict hardware guardrails + token/sequence similarity)
    """

    def __init__(self, db: Database, default_min_score: float = 0.78) -> None:
        self.db = db
        self.default_min_score = float(default_min_score)
        self._lock = threading.RLock()
        self._loaded = False
        self._by_id: Dict[str, _CatalogEntry] = {}
        self._by_category: Dict[str, List[_CatalogEntry]] = {}
        self._by_model_key: Dict[str, str] = {}
        self._by_mpn: Dict[str, str] = {}
        self._by_store_sku: Dict[Tuple[str, str], str] = {}

    def refresh(self) -> int:
        """Reload the catalog matching index from ``rigforge.db``."""
        rows = self.db.list_parts_for_matching()
        with self._lock:
            self._by_id.clear()
            self._by_category.clear()
            self._by_model_key.clear()
            self._by_mpn.clear()
            self._by_store_sku.clear()
            for row in rows:
                self._index_row_unlocked(row)
            self._loaded = True
            return len(self._by_id)

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.refresh()

    def index_part(self, part: Dict[str, Any], offer_skus: Optional[List[Tuple[str, str]]] = None) -> None:
        """Incrementally add or update a newly inserted part in the matcher index."""
        row = {
            "id": part["id"],
            "category": part["category"],
            "name": part["name"],
            "brand": part.get("brand", "Generic"),
            "model_key": part["model_key"],
            "specs": part.get("specs") or {},
            "color": part.get("color", "black"),
            "has_rgb": bool(part.get("has_rgb", False)),
            "offer_skus": offer_skus or [],
        }
        with self._lock:
            self._ensure_loaded()
            self._index_row_unlocked(row)

    def _index_row_unlocked(self, row: Dict[str, Any]) -> None:
        pid = row["id"]
        cat = str(row["category"]).lower()
        name = str(row["name"])
        brand = str(row.get("brand") or "Generic")
        model_key = str(row["model_key"])
        specs = dict(row.get("specs") or {})
        color = str(row.get("color") or "black")
        has_rgb = bool(row.get("has_rgb", False))
        canonical_key = make_model_key(cat, name, brand)
        norm_title = normalize_part_title(name, category=cat)
        tokens = set(norm_title.split())
        entry = _CatalogEntry(
            part_id=pid,
            category=cat,
            name=name,
            brand=brand,
            model_key=model_key,
            canonical_model_key=canonical_key,
            specs=specs,
            color=color,
            has_rgb=has_rgb,
            norm_title=norm_title,
            tokens=tokens,
            model_tokens=_extract_model_tokens(tokens),
            cpu_sig=_extract_cpu_signature(name) if cat == "cpu" else "",
        )

        # Replace existing entry cleanly if re-indexing
        old = self._by_id.get(pid)
        if old is not None and old.category in self._by_category:
            self._by_category[old.category] = [e for e in self._by_category[old.category] if e.part_id != pid]

        self._by_id[pid] = entry
        self._by_category.setdefault(cat, []).append(entry)
        self._by_model_key[model_key] = pid
        self._by_model_key.setdefault(canonical_key, pid)

        # Index explicit MPNs from part specs and title
        for code in extract_mpns(title=name, raw_specs=specs):
            norm_code = normalize_mpn(code)
            if norm_code:
                self._by_mpn.setdefault(norm_code, pid)

        # Index existing offer SKUs
        for store_id, sku in row.get("offer_skus") or []:
            norm_sku = normalize_mpn(sku)
            if not norm_sku:
                continue
            sid = str(store_id or "").lower()
            if sid:
                self._by_store_sku[(sid, norm_sku)] = pid
            # Avoid indexing synthetic seeded SKUs like "ELITEHUBS-RYZEN-7-..." as global MPNs
            sid_prefix = normalize_mpn(sid)
            is_synthetic = bool(sid_prefix and norm_sku.startswith(sid_prefix))
            if not is_synthetic and is_plausible_mpn(sku):
                self._by_mpn.setdefault(norm_sku, pid)

    def normalize_listing(
        self,
        listing: StoreListing,
        price_usd: float = 0.0,
        source: str = "live_sync",
    ) -> Optional[Dict[str, Any]]:
        """Parse and normalize a ``StoreListing`` into a RigForge part payload via ``spec_parser``."""
        # Strictly reject pre-built desktops / mini PCs / All-in-One desktops FIRST
        if is_prebuilt_desktop(listing.title):
            return None

        # Detect laptops FIRST so noisy retailer categories (e.g. gpu/cpu/monitor) never misclassify laptops
        cat_hint = "laptop" if is_laptop_title(listing.title, category_hint=listing.category) else listing.category

        desc_parts: List[str] = []
        if listing.raw_specs:
            for k, v in listing.raw_specs.items():
                if v not in (None, "", [], {}):
                    desc_parts.append(f"{k}: {v}")
        description = " | ".join(desc_parts)

        parsed = parse_product(
            title=listing.title,
            description=description,
            category_hint=cat_hint,
            vendor=listing.vendor,
            price_usd=price_usd,
            image_url=listing.image_url,
            source=source,
        )
        if not parsed:
            return None

        # Merge explicitly extracted MPNs and any non-conflicting structured raw_specs
        mpns = extract_mpns(
            title=listing.title,
            sku=listing.sku,
            mpn=listing.mpn,
            raw_specs=listing.raw_specs,
        )
        if mpns:
            parsed["specs"]["mpn"] = mpns[0]
            parsed["specs"]["mpns"] = mpns
        return parsed

    def match_listing(
        self,
        listing: StoreListing,
        *,
        price_usd: float = 0.0,
        min_score: Optional[float] = None,
        source: str = "live_sync",
    ) -> MatchResult:
        """Normalize a ``StoreListing`` and match it against existing parts in ``rigforge.db``."""
        parsed = self.normalize_listing(listing, price_usd=price_usd, source=source)
        if not parsed:
            return MatchResult(
                matched=False,
                part_id=None,
                model_key="",
                confidence=0.0,
                method="unparseable",
                normalized_part=None,
            )
        return self.match_parsed(
            parsed,
            sku=listing.sku,
            retailer=listing.retailer,
            mpn=listing.mpn,
            raw_specs=listing.raw_specs,
            min_score=min_score,
        )

    def match_parsed(
        self,
        parsed: Dict[str, Any],
        *,
        sku: str = "",
        retailer: str = "",
        mpn: str = "",
        raw_specs: Optional[Dict[str, Any]] = None,
        min_score: Optional[float] = None,
    ) -> MatchResult:
        """Match an already-parsed ``spec_parser.parse_product`` dict against ``rigforge.db``."""
        with self._lock:
            self._ensure_loaded()
            cat = str(parsed.get("category") or "").lower()
            name = str(parsed.get("name") or "")
            brand = str(parsed.get("brand") or "Generic")
            model_key = str(parsed.get("model_key") or make_model_key(cat, name, brand))
            specs = parsed.get("specs") or {}
            extracted_mpns = extract_mpns(
                title=name,
                sku=sku,
                mpn=mpn or str(specs.get("mpn") or ""),
                raw_specs=raw_specs or specs,
            )

            # Stage 1: Exact MPN match
            for code in extracted_mpns:
                norm_code = normalize_mpn(code)
                pid = self._by_mpn.get(norm_code)
                if pid and pid in self._by_id:
                    entry = self._by_id[pid]
                    if not cat or entry.category == cat:
                        return self._build_matched_result(entry, parsed, 1.0, "mpn", extracted_mpns)

            # Stage 1b: Exact same-store SKU match
            if retailer and sku:
                norm_sku = normalize_mpn(sku)
                pid = self._by_store_sku.get((retailer.strip().lower(), norm_sku))
                if pid and pid in self._by_id:
                    entry = self._by_id[pid]
                    if not cat or entry.category == cat:
                        return self._build_matched_result(entry, parsed, 0.99, "store_sku", extracted_mpns)

            # Stage 2: Exact model_key or canonical spec_parser model_key match
            canonical_key = make_model_key(cat, name, brand)
            for key in (model_key, canonical_key):
                pid = self._by_model_key.get(key)
                if pid and pid in self._by_id:
                    entry = self._by_id[pid]
                    if entry.category == cat and self._passes_guardrails(entry, parsed, name):
                        return self._build_matched_result(entry, parsed, 0.97, "model_key", extracted_mpns)

            # Stage 3: Spec-gated fuzzy match within same category
            threshold = self.default_min_score if min_score is None else float(min_score)
            candidates = self._by_category.get(cat, [])
            if not candidates:
                return MatchResult(
                    matched=False,
                    part_id=None,
                    model_key=model_key,
                    confidence=0.0,
                    method="new",
                    normalized_part=parsed,
                    extracted_mpns=extracted_mpns,
                )

            query_norm = normalize_part_title(name, category=cat)
            query_tokens = set(query_norm.split())
            query_model_tokens = _extract_model_tokens(query_tokens)
            query_sorted = " ".join(sorted(query_tokens))

            best_entry: Optional[_CatalogEntry] = None
            best_score = 0.0

            for entry in candidates:
                if not self._passes_guardrails(entry, parsed, name):
                    continue
                score = self._similarity_score(
                    query_norm=query_norm,
                    query_sorted=query_sorted,
                    query_tokens=query_tokens,
                    query_model_tokens=query_model_tokens,
                    entry=entry,
                )
                if score > best_score:
                    best_score = score
                    best_entry = entry

            if best_entry is not None and best_score >= threshold:
                return self._build_matched_result(
                    best_entry,
                    parsed,
                    round(best_score, 4),
                    "fuzzy",
                    extracted_mpns,
                )

            return MatchResult(
                matched=False,
                part_id=None,
                model_key=model_key,
                confidence=round(best_score, 4),
                method="new",
                normalized_part=parsed,
                extracted_mpns=extracted_mpns,
            )

    @staticmethod
    def _build_matched_result(
        entry: _CatalogEntry,
        parsed: Dict[str, Any],
        confidence: float,
        method: str,
        extracted_mpns: List[str],
    ) -> MatchResult:
        aligned = dict(parsed)
        aligned["id"] = entry.part_id
        aligned["model_key"] = entry.model_key
        aligned["category"] = entry.category
        return MatchResult(
            matched=True,
            part_id=entry.part_id,
            model_key=entry.model_key,
            confidence=confidence,
            method=method,
            normalized_part=aligned,
            matched_name=entry.name,
            extracted_mpns=extracted_mpns,
        )

    @staticmethod
    def _passes_guardrails(entry: _CatalogEntry, parsed: Dict[str, Any], raw_title: str) -> bool:
        """Hard hardware-spec constraints preventing false merges of distinct SKUs."""
        cat = entry.category
        p_specs = parsed.get("specs") or {}
        e_specs = entry.specs or {}
        p_brand = str(parsed.get("brand") or "Generic").lower()
        e_brand = str(entry.brand or "Generic").lower()

        # Brand must match when both are concrete known brands
        if p_brand != "generic" and e_brand != "generic" and p_brand != e_brand:
            return False

        if cat == "cpu":
            q_sig = _extract_cpu_signature(raw_title)
            if q_sig and entry.cpu_sig and q_sig != entry.cpu_sig:
                return False
            return True

        if cat == "gpu":
            p_chip = str(p_specs.get("chipset") or "").lower().strip()
            e_chip = str(e_specs.get("chipset") or "").lower().strip()
            if p_chip and e_chip and p_chip != e_chip:
                return False
            p_vram = int(p_specs.get("vram_gb") or 0)
            e_vram = int(e_specs.get("vram_gb") or 0)
            if p_vram and e_vram and p_vram != e_vram:
                return False
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            return True

        if cat == "motherboard":
            for key in ("chipset", "socket", "ddr_type", "form_factor"):
                pv = str(p_specs.get(key) or "").upper()
                ev = str(e_specs.get(key) or "").upper()
                if pv and ev and pv != ev:
                    return False
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            return True

        if cat == "ram":
            for key in ("ddr_type", "capacity_gb", "speed_mts"):
                pv = p_specs.get(key)
                ev = e_specs.get(key)
                if pv and ev and str(pv).upper() != str(ev).upper():
                    return False
            p_cl = int(p_specs.get("cl") or 0)
            e_cl = int(e_specs.get("cl") or 0)
            if p_cl and e_cl and p_cl != e_cl:
                return False
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            if bool(parsed.get("has_rgb")) != bool(entry.has_rgb):
                return False
            return True

        if cat == "storage":
            p_cap = int(p_specs.get("capacity_gb") or 0)
            e_cap = int(e_specs.get("capacity_gb") or 0)
            if p_cap and e_cap and p_cap != e_cap:
                return False
            p_if = str(p_specs.get("interface") or "").upper()
            e_if = str(e_specs.get("interface") or "").upper()
            if p_if and e_if and p_if != e_if:
                return False
            return True

        if cat == "psu":
            p_w = int(p_specs.get("wattage") or 0)
            e_w = int(e_specs.get("wattage") or 0)
            if p_w and e_w and p_w != e_w:
                return False
            p_ff = str(p_specs.get("form_factor") or "").upper()
            e_ff = str(e_specs.get("form_factor") or "").upper()
            if p_ff and e_ff and p_ff != e_ff:
                return False
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            return True

        if cat == "cooler":
            p_type = str(p_specs.get("type") or "").upper()
            e_type = str(e_specs.get("type") or "").upper()
            if p_type and e_type and p_type != e_type:
                return False
            if p_type == "AIO":
                p_rad = int(p_specs.get("rad_size_mm") or 0)
                e_rad = int(e_specs.get("rad_size_mm") or 0)
                if p_rad and e_rad and p_rad != e_rad:
                    return False
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            return True

        if cat == "case":
            if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
                return False
            return True

        if cat == "monitor":
            p_sz = float(p_specs.get("size_inches") or 0)
            e_sz = float(e_specs.get("size_inches") or 0)
            if p_sz and e_sz and abs(p_sz - e_sz) > 1.0:
                return False
            p_res = str(p_specs.get("resolution") or "").upper()
            e_res = str(e_specs.get("resolution") or "").upper()
            if p_res and e_res and p_res != e_res:
                return False
            return True

        if cat == "laptop":
            for key in ("cpu", "gpu"):
                pv = str(p_specs.get(key) or "").lower().strip()
                ev = str(e_specs.get(key) or "").lower().strip()
                if pv and ev and pv != "unknown cpu" and ev != "unknown cpu" and pv != ev:
                    return False
            for num_key in ("ram_gb", "storage_gb"):
                pv_n = int(p_specs.get(num_key) or 0)
                ev_n = int(e_specs.get(num_key) or 0)
                if pv_n and ev_n and pv_n != ev_n:
                    return False
            p_sz = float(p_specs.get("screen_size") or 0)
            e_sz = float(e_specs.get("screen_size") or 0)
            if p_sz and e_sz and abs(p_sz - e_sz) > 0.6:
                return False
            return True

        # Peripherals (keyboard / mouse / headset)
        if _normalize_color_bucket(parsed.get("color", "black")) != _normalize_color_bucket(entry.color):
            return False
        if "wireless" in p_specs and "wireless" in e_specs:
            if bool(p_specs["wireless"]) != bool(e_specs["wireless"]):
                return False
        return True

    @staticmethod
    def _similarity_score(
        *,
        query_norm: str,
        query_sorted: str,
        query_tokens: Set[str],
        query_model_tokens: Set[str],
        entry: _CatalogEntry,
    ) -> float:
        if not query_tokens or not entry.tokens:
            return 0.0

        inter = query_tokens & entry.tokens
        if not inter:
            return 0.0

        precision = len(inter) / len(query_tokens)
        recall = len(inter) / len(entry.tokens)
        token_f1 = (2.0 * precision * recall) / (precision + recall)

        # Subset/containment score (catalog names are often concise while store titles add extra adjectives)
        min_len = min(len(query_tokens), len(entry.tokens))
        containment = len(inter) / min_len if min_len else 0.0

        # Alphanumeric model token overlap (e.g. "990", "sn850x", "b650m", "rm850e", "lancool", "216")
        if entry.model_tokens and query_model_tokens:
            m_inter = entry.model_tokens & query_model_tokens
            m_recall = len(m_inter) / len(entry.model_tokens)
            m_prec = len(m_inter) / len(query_model_tokens)
            model_score = (2.0 * m_prec * m_recall) / (m_prec + m_recall) if (m_prec + m_recall) else 0.0
        else:
            model_score = token_f1

        entry_sorted = " ".join(sorted(entry.tokens))
        seq_raw = difflib.SequenceMatcher(None, query_norm, entry.norm_title).ratio()
        seq_sorted = difflib.SequenceMatcher(None, query_sorted, entry_sorted).ratio()
        seq_score = max(seq_raw, seq_sorted)

        combined = (
            0.34 * token_f1
            + 0.24 * containment
            + 0.22 * model_score
            + 0.20 * seq_score
        )

        # Penalize if catalog entry has distinctive non-brand series words completely absent from query
        # (e.g., "Flare X5" vs "Trident Z5", "Pulse" vs "Nitro+", "Windforce" vs "Aero")
        brand_tokens = set(normalize_part_title(entry.brand).split())
        entry_alpha = {t for t in entry.tokens if t.isalpha() and len(t) >= 3 and t not in brand_tokens}
        query_alpha = {t for t in query_tokens if t.isalpha() and len(t) >= 3 and t not in brand_tokens}
        if entry_alpha and query_alpha:
            alpha_overlap = len(entry_alpha & query_alpha) / len(entry_alpha)
            if alpha_overlap < 0.35:
                combined *= 0.72

        return min(1.0, combined)
