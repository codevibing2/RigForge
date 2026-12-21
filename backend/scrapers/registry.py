"""Auto-discovery and registration registry for RigForge store scraper plugins."""

from __future__ import annotations

import importlib
import inspect
import os
import pkgutil
import sys
import threading
import zipfile
import zipimport
from typing import Any, Dict, List, Optional, Set, Type

from .base import BaseScraper

INFRASTRUCTURE_MODULES: Set[str] = {
    "__init__",
    "base",
    "matcher",
    "registry",
    "sync_manager",
    "adapters",
}


def _find_enclosing_zip(path: str) -> Optional[str]:
    cur = os.path.abspath(path)
    while True:
        if os.path.isfile(cur) and zipfile.is_zipfile(cur):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _iter_submodule_names(package: Any) -> List[str]:
    """Enumerate child module names in source trees, .pyz zipapps, and PyInstaller bundles."""
    pkg_name: str = package.__name__
    names: Set[str] = set()

    # 1. Standard pkgutil discovery (works for filesystem & many custom importers)
    pkg_path = getattr(package, "__path__", None)
    if pkg_path is not None:
        try:
            for mod_info in pkgutil.iter_modules(pkg_path):
                names.add(mod_info.name)
        except Exception:
            pass

    # 2. Zipapp (.pyz / RigForge.exe) explicit fallback
    loader = getattr(package, "__loader__", None)
    archive_path: Optional[str] = None
    if isinstance(loader, zipimport.zipimporter):
        archive_path = loader.archive
    elif getattr(package, "__file__", None):
        archive_path = _find_enclosing_zip(package.__file__)

    if archive_path and os.path.isfile(archive_path):
        prefix = pkg_name.replace(".", "/") + "/"
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                for entry in zf.namelist():
                    if not entry.startswith(prefix):
                        continue
                    rel = entry[len(prefix) :]
                    if not rel or "__pycache__" in rel:
                        continue
                    parts = rel.split("/")
                    if len(parts) == 1 and parts[0].endswith(".py"):
                        mod_short = parts[0][:-3]
                        if mod_short != "__init__":
                            names.add(mod_short)
                    elif len(parts) == 2 and parts[1] == "__init__.py":
                        names.add(parts[0])
        except Exception:
            pass

    # 3. PyInstaller frozen bundle fallback (PyiFrozenImporter.toc)
    if getattr(sys, "frozen", False):
        toc = getattr(loader, "toc", None)
        if toc:
            dot_prefix = pkg_name + "."
            for mod_full in toc:
                if isinstance(mod_full, str) and mod_full.startswith(dot_prefix):
                    rest = mod_full[len(dot_prefix) :]
                    if rest and "." not in rest:
                        names.add(rest)

    return sorted(names)


class ScraperRegistry:
    """Thread-safe registry that auto-discovers ``BaseScraper`` subclasses in ``backend/scrapers/``."""

    def __init__(self, package_name: str = "backend.scrapers") -> None:
        self.package_name = package_name
        self._lock = threading.RLock()
        self._scrapers: Dict[str, Type[BaseScraper]] = {}
        self._discovery_errors: Dict[str, str] = {}
        self._discovered = False

    @property
    def discovery_errors(self) -> Dict[str, str]:
        with self._lock:
            return dict(self._discovery_errors)

    def clear(self) -> None:
        with self._lock:
            self._scrapers.clear()
            self._discovery_errors.clear()
            self._discovered = False

    def register(
        self,
        scraper_cls: Type[BaseScraper],
        *,
        overwrite: bool = True,
    ) -> Type[BaseScraper]:
        """Validate and register a concrete ``BaseScraper`` subclass."""
        if not inspect.isclass(scraper_cls) or not issubclass(scraper_cls, BaseScraper):
            raise TypeError(f"{scraper_cls!r} must be a subclass of BaseScraper")
        if scraper_cls is BaseScraper or inspect.isabstract(scraper_cls):
            raise TypeError(f"{scraper_cls.__name__} must be a concrete BaseScraper subclass")
        store_id = str(getattr(scraper_cls, "store_id", "") or "").strip().lower()
        if not store_id:
            raise ValueError(f"{scraper_cls.__name__} must define a non-empty class attribute `store_id`")

        with self._lock:
            if not overwrite and store_id in self._scrapers:
                raise ValueError(f"Scraper already registered for store_id={store_id!r}")
            self._scrapers[store_id] = scraper_cls
        return scraper_cls

    def unregister(self, store_id: str) -> bool:
        key = str(store_id or "").strip().lower()
        with self._lock:
            return self._scrapers.pop(key, None) is not None

    def discover(self, package_name: Optional[str] = None, *, force: bool = False) -> Dict[str, Type[BaseScraper]]:
        """Auto-discover and register all concrete ``BaseScraper`` subclasses in the scrapers package."""
        target_pkg = package_name or self.package_name
        with self._lock:
            if self._discovered and not force and target_pkg == self.package_name:
                return dict(self._scrapers)

            pkg = importlib.import_module(target_pkg)
            submodules = _iter_submodule_names(pkg)

            for mod_short in submodules:
                if mod_short.startswith("_") or mod_short in INFRASTRUCTURE_MODULES:
                    continue
                full_name = f"{target_pkg}.{mod_short}"
                try:
                    mod = importlib.import_module(full_name)
                except Exception as exc:
                    self._discovery_errors[full_name] = str(exc)
                    continue

                for _, obj in inspect.getmembers(mod, inspect.isclass):
                    if obj is BaseScraper or not issubclass(obj, BaseScraper):
                        continue
                    if inspect.isabstract(obj):
                        continue
                    # Avoid re-registering imported classes from other modules
                    if obj.__module__ != mod.__name__:
                        continue
                    if not str(getattr(obj, "store_id", "") or "").strip():
                        continue
                    self.register(obj, overwrite=True)

            if target_pkg == self.package_name:
                self._discovered = True
            return dict(self._scrapers)

    def get(self, store_id: str, *, include_templates: bool = True) -> Optional[Type[BaseScraper]]:
        key = str(store_id or "").strip().lower()
        with self._lock:
            cls = self._scrapers.get(key)
            if cls is None:
                return None
            if not include_templates and getattr(cls, "is_template", False):
                return None
            return cls

    def create(
        self,
        store_id: str,
        config: Optional[Dict[str, Any]] = None,
        *,
        include_templates: bool = False,
        **kwargs: Any,
    ) -> BaseScraper:
        cls = self.get(store_id, include_templates=include_templates)
        if cls is None:
            raise KeyError(f"No registered scraper plugin for store_id={store_id!r}")
        return cls(config=config, **kwargs)

    def list_scrapers(
        self,
        *,
        include_disabled: bool = False,
        include_templates: bool = False,
        region: Optional[str] = None,
    ) -> List[Type[BaseScraper]]:
        reg_upper = region.strip().upper() if region else None
        with self._lock:
            out: List[Type[BaseScraper]] = []
            for sid in sorted(self._scrapers.keys()):
                cls = self._scrapers[sid]
                if not include_templates and getattr(cls, "is_template", False):
                    continue
                if not include_disabled and not getattr(cls, "enabled", True):
                    continue
                if reg_upper and str(getattr(cls, "region", "")).upper() != reg_upper:
                    continue
                out.append(cls)
            return out

    def list_metadata(
        self,
        *,
        include_disabled: bool = False,
        include_templates: bool = False,
        region: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return [
            cls.metadata()
            for cls in self.list_scrapers(
                include_disabled=include_disabled,
                include_templates=include_templates,
                region=region,
            )
        ]


_DEFAULT_REGISTRY = ScraperRegistry()


def get_registry(*, auto_discover: bool = True) -> ScraperRegistry:
    """Return the process-wide scraper registry, optionally running auto-discovery."""
    if auto_discover:
        _DEFAULT_REGISTRY.discover()
    return _DEFAULT_REGISTRY


def discover_scrapers(*, force: bool = False) -> Dict[str, Type[BaseScraper]]:
    """Auto-discover and return all registered ``BaseScraper`` plugins."""
    return _DEFAULT_REGISTRY.discover(force=force)


def register_scraper(scraper_cls: Type[BaseScraper]) -> Type[BaseScraper]:
    """Register a ``BaseScraper`` subclass on the global registry (usable as a decorator)."""
    return _DEFAULT_REGISTRY.register(scraper_cls)
