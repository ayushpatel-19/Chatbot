# """
# connectors/registry.py — Connector Auto-Discovery Registry
# ===========================================================

# FIXES applied (2025-03-16):

#   Bug 1: Missing .get(source_type) method.
#          ingestion_service.py calls  connector_registry.get(ext)
#          to get a connector instance before calling connector.connect(cfg).
#          The previous version only had .load() which is a different call-site
#          pattern. Added .get() that returns a connector instance (or None).

#   Bug 2: auto_discover called connector.load(config) internally, but every
#          connector implements async def connect(cfg). Fixed: the registry
#          does NOT call connect() — it just stores instances. .get() returns
#          the instance so the caller can call .connect() themselves (matching
#          what ingestion_service already does).

#   Bug 3: auto_discover tried to instantiate connectors via attr() while the
#          old base.py had load() as the abstract method mismatch — fixed by
#          base.py correction (abstract method is now connect()).
# """

# from __future__ import annotations

# import importlib
# import inspect
# import logging
# import pkgutil
# from pathlib import Path
# from typing import Dict, List, Optional, Type

# from app.services.connectors.base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)


# class ConnectorRegistry:
#     """
#     Auto-discovers and stores all BaseConnector subclasses found in the
#     connectors/ package directory.

#     Usage (matches ingestion_service.py call-sites):
#         connector_registry.auto_discover()            # called once at startup

#         connector = connector_registry.get("csv")     # returns instance or None
#         result    = await connector.connect(cfg)      # caller does the async call

#         # Or use the convenience async helper:
#         result = await connector_registry.connect(cfg)
#     """

#     def __init__(self) -> None:
#         self._connectors: Dict[str, BaseConnector] = {}

#     # ── Discovery ─────────────────────────────────────────────────────────────

#     def auto_discover(self) -> None:
#         """
#         Scan the connectors/ package and register every BaseConnector subclass.
#         Safe to call multiple times (idempotent after first run).
#         """
#         package_dir = Path(__file__).parent
#         package_name = "app.services.connectors"

#         for _, module_name, _ in pkgutil.iter_modules([str(package_dir)]):
#             if module_name in ("base", "registry", "__init__"):
#                 continue
#             try:
#                 mod = importlib.import_module(f"{package_name}.{module_name}")
#                 for _attr_name, obj in inspect.getmembers(mod, inspect.isclass):
#                     if (
#                         issubclass(obj, BaseConnector)
#                         and obj is not BaseConnector
#                         and obj.source_type          # skip classes with empty source_type
#                     ):
#                         self._register_cls(obj)
#             except Exception as exc:
#                 logger.warning("⚠️  Could not load connector module '%s': %s", module_name, exc)

#         logger.info(
#             "🔌 %d connector(s) registered: %s",
#             len(self._connectors),
#             sorted(self._connectors.keys()),
#         )

#     def _register_cls(self, cls: Type[BaseConnector]) -> None:
#         key = cls.source_type.lower()
#         if key not in self._connectors:
#             try:
#                 self._connectors[key] = cls()
#                 logger.debug("  registered: %s (%s)", key, cls.__name__)
#             except Exception as exc:
#                 logger.warning("  could not instantiate %s: %s", cls.__name__, exc)

#     # ── Lookup ────────────────────────────────────────────────────────────────

#     def get(self, source_type: str) -> Optional[BaseConnector]:
#         """
#         Return a connector instance for the given source_type, or None.

#         This is the method ingestion_service.py calls:
#             connector = connector_registry.get(ext)
#             result    = await connector.connect(cfg)
#         """
#         return self._connectors.get(source_type.lower())

#     def has(self, source_type: str) -> bool:
#         return source_type.lower() in self._connectors

#     # ── Convenience async helper ──────────────────────────────────────────────

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         """
#         Look up the connector for cfg.source_type and call connect().
#         Returns an error ConnectorResult if no connector is found.
#         """
#         connector = self.get(cfg.source_type)
#         if connector is None:
#             return ConnectorResult(
#                 success=False,
#                 error=(
#                     f"No connector registered for source type '{cfg.source_type}'. "
#                     f"Available: {sorted(self._connectors.keys())}"
#                 ),
#             )
#         try:
#             return await connector.connect(cfg)
#         except Exception as exc:
#             logger.error("Connector '%s' raised: %s", cfg.source_type, exc)
#             return ConnectorResult(success=False, error=str(exc))

#     # ── Catalogue ─────────────────────────────────────────────────────────────

#     def list_all(self) -> List[Dict]:
#         """Return UI-friendly list of all registered connectors."""
#         rows = []
#         for _key, inst in self._connectors.items():
#             rows.append({
#                 "source_type":    inst.source_type,
#                 "display_name":   getattr(inst, "display_name",   inst.source_type),
#                 "category":       getattr(inst, "category",       "other"),
#                 "description":    getattr(inst, "description",    ""),
#                 "icon":           getattr(inst, "icon",           "🔌"),
#                 "requires_auth":  getattr(inst, "requires_auth",  False),
#                 "supports_query": getattr(inst, "supports_query", False),
#                 "config_fields":  getattr(inst, "config_fields",  []),
#             })
#         return sorted(rows, key=lambda r: (r["category"], r["display_name"]))

#     def list_by_category(self) -> Dict[str, List[Dict]]:
#         """Return connectors grouped by category."""
#         from collections import defaultdict
#         groups: Dict[str, List] = defaultdict(list)
#         for item in self.list_all():
#             groups[item["category"]].append(item)
#         return dict(groups)

#     def __len__(self) -> int:
#         return len(self._connectors)

#     def __repr__(self) -> str:
#         return f"<ConnectorRegistry {sorted(self._connectors.keys())}>"


# # ── Global singleton ──────────────────────────────────────────────────────────
# connector_registry = ConnectorRegistry()