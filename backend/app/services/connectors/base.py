# """
# connectors/base.py — Base Connector Contract
# =============================================

# FIXES applied (all bugs confirmed by import test 2025-03-16):

#   Bug 1: ok() / err() / safe_df() were missing — all connectors call
#          self.ok(df, cfg) and self.err(msg, cfg) which raised AttributeError
#          on every connect() call.

#   Bug 2: Abstract method was named load() but every connector implements
#          connect(). Python's ABC refused to instantiate any subclass with
#          TypeError: Can't instantiate abstract class.

#   Bug 3: ConnectorConfig was stripped to 5 fields (source_type, name,
#          file_path, connection_string, options). All connectors access
#          cfg.host, cfg.port, cfg.database, cfg.username, cfg.password,
#          cfg.query, cfg.table, cfg.file_content, cfg.extra, etc. — 28
#          fields were missing, causing AttributeError on every real connect.

#   Bug 4a: ConnectorResult used field name 'dataframe' but ingestion_service
#           accesses result.df — restored to 'df' with row_count / columns
#           auto-populated in __post_init__.

#   Bug 4b: ConnectorConfig used field 'name' but ingestion_service builds
#           configs with keyword source_name= — restored to 'source_name'.
# """

# from __future__ import annotations

# import logging
# from abc import ABC, abstractmethod
# from dataclasses import dataclass, field
# from typing import Any, Dict, List, Optional

# import pandas as pd

# logger = logging.getLogger(__name__)


# @dataclass
# class ConnectorConfig:
#     """
#     Universal config passed into every connector.
#     Each connector reads only the keys it needs — unused fields are None.
#     """
#     # ── Common ────────────────────────────────────────────────────────────────
#     source_name: str = ""
#     source_type: str = ""          # e.g. "mysql", "s3", "rest_api"

#     # ── File-based ────────────────────────────────────────────────────────────
#     file_path:    Optional[str]   = None
#     file_content: Optional[bytes] = None
#     file_name:    Optional[str]   = None

#     # ── SQL / DB ──────────────────────────────────────────────────────────────
#     host:              Optional[str] = None
#     port:              Optional[int] = None
#     database:          Optional[str] = None
#     username:          Optional[str] = None
#     password:          Optional[str] = None
#     query:             Optional[str] = None   # custom SQL or filter string
#     table:             Optional[str] = None
#     connection_string: Optional[str] = None

#     # ── Cloud storage ─────────────────────────────────────────────────────────
#     bucket:       Optional[str] = None
#     key:          Optional[str] = None   # S3 key / blob path
#     prefix:       Optional[str] = None
#     region:       Optional[str] = None
#     access_key:   Optional[str] = None
#     secret_key:   Optional[str] = None
#     account_name: Optional[str] = None  # Azure storage account
#     container:    Optional[str] = None  # Azure blob container

#     # ── API ───────────────────────────────────────────────────────────────────
#     url:           Optional[str]            = None
#     headers:       Optional[Dict[str, str]] = None
#     params:        Optional[Dict[str, Any]] = None
#     body:          Optional[Dict[str, Any]] = None
#     auth_token:    Optional[str]            = None
#     api_key:       Optional[str]            = None
#     graphql_query: Optional[str]            = None

#     # ── Streaming / message queues ────────────────────────────────────────────
#     topic:             Optional[str] = None
#     group_id:          Optional[str] = None
#     bootstrap_servers: Optional[str] = None
#     max_messages:      int           = 1000

#     # ── Web scraping ──────────────────────────────────────────────────────────
#     css_selector: Optional[str] = None
#     xpath:        Optional[str] = None
#     max_pages:    int           = 1

#     # ── NoSQL / Graph ─────────────────────────────────────────────────────────
#     collection: Optional[str]            = None
#     filter:     Optional[Dict[str, Any]] = None

#     # ── Generic overflow ─────────────────────────────────────────────────────
#     extra: Dict[str, Any] = field(default_factory=dict)


# @dataclass
# class ConnectorResult:
#     """Standardised result every connector must return."""
#     success:     bool
#     df:          Optional[pd.DataFrame] = None   # ingestion_service uses result.df
#     source_type: str                    = ""
#     source_name: str                    = ""
#     row_count:   int                    = 0
#     columns:     List[str]              = field(default_factory=list)
#     metadata:    Dict[str, Any]         = field(default_factory=dict)
#     error:       Optional[str]          = None
#     raw:         Optional[Any]          = None   # original payload for debugging

#     def __post_init__(self) -> None:
#         if self.df is not None and self.success:
#             self.row_count = len(self.df)
#             self.columns   = list(self.df.columns)


# class BaseConnector(ABC):
#     """
#     Abstract base for every data-source connector.

#     To add a new connector:
#       1. Create connectors/my_source.py
#       2. Subclass BaseConnector
#       3. Set  source_type = "my_source"  (must be unique)
#       4. Implement  async def connect(self, cfg: ConnectorConfig) -> ConnectorResult
#       5. The registry auto-discovers it at startup — no manual registration needed.

#     Contract:
#       • connect() must NEVER raise — catch everything and return self.err(msg, cfg).
#       • Return self.ok(df, cfg) on success, self.err(msg, cfg) on failure.
#     """

#     # ── Subclasses set these ──────────────────────────────────────────────────
#     source_type:    str            = ""      # e.g. "mysql", "csv", "s3"
#     display_name:   str            = ""      # shown in UI
#     category:       str            = "other" # files|database|cloud|api|streaming|nosql|saas
#     description:    str            = ""
#     icon:           str            = "🔌"

#     supports_query:   bool              = False
#     supports_preview: bool              = True
#     requires_auth:    bool              = False
#     config_fields:    List[Dict[str, Any]] = []

#     # ── Required ──────────────────────────────────────────────────────────────
#     @abstractmethod
#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         """
#         Fetch data from the source. Must never raise — catch internally.
#         Return self.ok(df, cfg) on success, self.err(message, cfg) on failure.
#         """
#         ...

#     # ── Helpers (available to all subclasses) ─────────────────────────────────
#     def ok(self, df: pd.DataFrame, cfg: ConnectorConfig, **meta) -> ConnectorResult:
#         """Return a successful ConnectorResult with the given DataFrame."""
#         return ConnectorResult(
#             success=True,
#             df=df,
#             source_type=self.source_type,
#             source_name=cfg.source_name,
#             metadata=meta,
#         )

#     def err(self, message: str, cfg: ConnectorConfig) -> ConnectorResult:
#         """Return a failed ConnectorResult with the given error message."""
#         logger.error("[%s] %s", self.source_type, message)
#         return ConnectorResult(
#             success=False,
#             source_type=self.source_type,
#             source_name=cfg.source_name,
#             error=message,
#         )

#     def safe_df(self, data: Any) -> pd.DataFrame:
#         """
#         Convert common response shapes into a flat DataFrame.

#         Handles: list-of-dicts, list-of-scalars, dict-with-records-key,
#                  plain dict (single row), existing DataFrame.
#         """
#         if isinstance(data, pd.DataFrame):
#             return data
#         if isinstance(data, list):
#             if not data:
#                 return pd.DataFrame()
#             return pd.json_normalize(data) if isinstance(data[0], dict) else pd.DataFrame(data)
#         if isinstance(data, dict):
#             for key in ("data", "records", "items", "results", "rows", "value"):
#                 if key in data and isinstance(data[key], list):
#                     return self.safe_df(data[key])
#             return pd.DataFrame([data])
#         return pd.DataFrame()