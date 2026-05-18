# # connectors/specialized_connectors.py
# """
# Specialized Connectors:
# Vector Databases (Pinecone, FAISS, Weaviate)
# Social Media, Market Data, IoT/Logs, ERP/CRM, BI Tools, Geospatial
# """
# from __future__ import annotations

# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)


# # ══════════════════════════════════════════════════════════════════════════════
# #  VECTOR DATABASES
# # ══════════════════════════════════════════════════════════════════════════════

# class PineconeConnector(BaseConnector):
#     source_type    = "pinecone"
#     display_name   = "Pinecone"
#     category       = "vector_db"
#     description    = "Pinecone vector database — fetch index stats and vectors"
#     icon           = "🌲"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",  "type": "password", "label": "Pinecone API Key"},
#         {"name": "extra",    "type": "textarea", "label": "Config JSON (environment, index_name, namespace)"},
#         {"name": "query",    "type": "textarea", "label": "Metadata Filter JSON (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import pinecone
#             import json
#             extra   = cfg.extra or {}
#             from pinecoce import Pinecone
#             Pinecone(api_key=cfg.api_key, environment=extra.get("environment", "us-east1-gcp"))
#             index   = pinecone.Index(extra.get("index_name", "default"))
#             stats   = index.describe_index_stats()
#             records = [{"stat": k, "value": str(v)} for k, v in stats.items()]
#             return self.ok(pd.DataFrame(records), cfg, index_stats=stats)
#         except ImportError:
#             return self.err("pinecone-client not installed. Run: pip install pinecone-client", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class WeaviateConnector(BaseConnector):
#     source_type    = "weaviate"
#     display_name   = "Weaviate"
#     category       = "vector_db"
#     description    = "Weaviate vector database"
#     icon           = "🔮"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",      "type": "text",     "label": "Weaviate URL", "placeholder": "http://localhost:8080"},
#         {"name": "api_key",  "type": "password", "label": "API Key (optional)"},
#         {"name": "extra",    "type": "textarea", "label": "Config JSON (class_name)"},
#         {"name": "query",    "type": "textarea", "label": "GraphQL Query (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import weaviate
#             import json
#             extra   = cfg.extra or {}
#             auth    = weaviate.AuthApiKey(cfg.api_key) if cfg.api_key else None
#             client  = weaviate.Client(cfg.url or "http://localhost:8080", auth_client_secret=auth)
#             class_n = extra.get("class_name", "")
#             if class_n:
#                 result  = client.query.get(class_n).with_limit(1000).do()
#                 records = result.get("data", {}).get("Get", {}).get(class_n, [])
#             else:
#                 schema  = client.schema.get()
#                 classes = schema.get("classes", [])
#                 records = [{"class": c.get("class"), "properties": len(c.get("properties", []))} for c in classes]
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("weaviate-client not installed. Run: pip install weaviate-client", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class FAISSConnector(BaseConnector):
#     source_type    = "faiss"
#     display_name   = "FAISS Index"
#     category       = "vector_db"
#     description    = "FAISS local vector index — reads metadata/docstore"
#     icon           = "🔍"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "file",  "type": "file", "label": "FAISS Index File", "accept": ".faiss,.index"},
#         {"name": "extra", "type": "text", "label": "Metadata File Path (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import faiss
#             import json
#             import numpy as np
#             index = faiss.read_index(cfg.file_path)
#             records = [{"vector_id": i, "dimension": index.d} for i in range(min(index.ntotal, 1000))]
#             return self.ok(pd.DataFrame(records), cfg, total_vectors=index.ntotal, dimension=index.d)
#         except ImportError:
#             return self.err("faiss-cpu not installed. Run: pip install faiss-cpu", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  SOCIAL MEDIA & MARKET DATA
# # ══════════════════════════════════════════════════════════════════════════════

# class TwitterConnector(BaseConnector):
#     source_type    = "twitter"
#     display_name   = "Twitter / X"
#     category       = "social"
#     description    = "Twitter/X API v2 — recent tweets search"
#     icon           = "🐦"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "auth_token", "type": "password", "label": "Bearer Token"},
#         {"name": "query",      "type": "text",     "label": "Search Query", "placeholder": "#AI OR from:openai"},
#         {"name": "max_messages", "type": "number", "label": "Max Tweets",  "placeholder": "100"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             headers = {"Authorization": f"Bearer {cfg.auth_token}"}
#             params  = {
#                 "query":        cfg.query or "AI",
#                 "max_results":  min(cfg.max_messages or 100, 100),
#                 "tweet.fields": "created_at,author_id,public_metrics,lang",
#             }
#             async with httpx.AsyncClient(timeout=20) as client:
#                 resp = await client.get(
#                     "https://api.twitter.com/2/tweets/search/recent",
#                     headers=headers, params=params
#                 )
#             resp.raise_for_status()
#             tweets = resp.json().get("data", [])
#             return self.ok(pd.json_normalize(tweets).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class MarketDataConnector(BaseConnector):
#     source_type    = "market_data"
#     display_name   = "Market Data (Yahoo Finance)"
#     category       = "financial"
#     description    = "Stock prices, OHLCV data via yfinance"
#     icon           = "📈"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "query",  "type": "text",   "label": "Ticker Symbol(s)", "placeholder": "AAPL, MSFT, GOOG"},
#         {"name": "params", "type": "textarea","label": "Config JSON", "placeholder": '{"period": "1y", "interval": "1d"}'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import yfinance as yf
#             import json

#             tickers = [t.strip() for t in (cfg.query or "AAPL").split(",")]
#             params  = json.loads(cfg.params) if isinstance(cfg.params, str) and cfg.params else {}
#             period  = params.get("period", "1y")
#             interval= params.get("interval", "1d")

#             dfs = []
#             for ticker in tickers:
#                 df      = yf.download(ticker, period=period, interval=interval, progress=False)
#                 df["_ticker"] = ticker
#                 df = df.reset_index()
#                 dfs.append(df)

#             combined = pd.concat(dfs, ignore_index=True).fillna("")
#             return self.ok(combined, cfg, tickers=tickers)
#         except ImportError:
#             return self.err("yfinance not installed. Run: pip install yfinance", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  LOGS & OBSERVABILITY
# # ══════════════════════════════════════════════════════════════════════════════

# class ApplicationLogConnector(BaseConnector):
#     source_type    = "app_logs"
#     display_name   = "Application Logs"
#     category       = "observability"
#     description    = "Parse application log files (structured or unstructured)"
#     icon           = "📋"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "file",   "type": "file", "label": "Log File", "accept": ".log,.txt"},
#         {"name": "query",  "type": "text", "label": "Filter Pattern (regex, optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import re
#             from pathlib import Path

#             # #85 — Jail file_path to the upload directory.
#             # An authenticated user must not be able to read /etc/passwd
#             # by configuring file_path: "/etc/passwd".
#             if cfg.file_path and not cfg.file_content:
#                 from app.config import settings as _cfg_settings
#                 _upload_root = Path(_cfg_settings.UPLOAD_DIR).resolve()
#                 _requested   = Path(cfg.file_path).resolve()
#                 if not str(_requested).startswith(str(_upload_root)):
#                     return self.err(
#                         "file_path must be inside the upload directory", cfg
#                     )

#             content = cfg.file_content.decode("utf-8", errors="replace") if cfg.file_content \
#                       else Path(cfg.file_path).read_text(errors="replace")
#             lines   = content.splitlines()
#             pattern = cfg.query

#             # #86 — ReDoS protection: validate the regex pattern before use.
#             # A catastrophic backtracking pattern like (a+)+$ can hang the
#             # server for minutes on a large log file.
#             compiled_pattern = None
#             if pattern:
#                 try:
#                     compiled_pattern = re.compile(pattern, re.IGNORECASE)
#                 except re.error as _re_err:
#                     return self.err(f"Invalid regex pattern: {_re_err}", cfg)
#                 # Run the match inside a thread with a hard timeout so even
#                 # a backtracking pattern can only consume a bounded time slice.
#                 import concurrent.futures as _cf
#                 _executor = _cf.ThreadPoolExecutor(max_workers=1)

#             records = []
#             for i, line in enumerate(lines):
#                 if compiled_pattern:
#                     # Timeout each individual regex match at 2 seconds
#                     try:
#                         future = _executor.submit(compiled_pattern.search, line)
#                         match  = future.result(timeout=2)
#                         if not match:
#                             continue
#                     except _cf.TimeoutError:
#                         return self.err(
#                             "Regex pattern timed out — possible catastrophic backtracking. "
#                             "Simplify the pattern.",
#                             cfg,
#                         )
#                 # Try to parse JSON logs
#                 try:
#                     import json
#                     parsed = json.loads(line)
#                     parsed["_line"] = i + 1
#                     records.append(parsed)
#                 except Exception:
#                     records.append({"_line": i + 1, "message": line})

#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class ServerMetricsConnector(BaseConnector):
#     source_type    = "server_metrics"
#     display_name   = "Server Metrics (Prometheus)"
#     category       = "observability"
#     description    = "Prometheus metrics endpoint"
#     icon           = "📊"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",   "type": "text", "label": "Prometheus URL", "placeholder": "http://localhost:9090"},
#         {"name": "query", "type": "text", "label": "PromQL Query",   "placeholder": "up"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             base_url = (cfg.url or "http://localhost:9090").rstrip("/")
#             promql   = cfg.query or "up"
#             async with httpx.AsyncClient(timeout=10) as client:
#                 resp = await client.get(f"{base_url}/api/v1/query", params={"query": promql})
#             resp.raise_for_status()
#             result  = resp.json().get("data", {}).get("result", [])
#             records = []
#             for r in result:
#                 row = {"metric": str(r.get("metric", {})), "timestamp": r["value"][0], "value": r["value"][1]}
#                 row.update(r.get("metric", {}))
#                 records.append(row)
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  ERP / CRM / BI
# # ══════════════════════════════════════════════════════════════════════════════

# class HubSpotConnector(BaseConnector):
#     source_type    = "hubspot"
#     display_name   = "HubSpot CRM"
#     category       = "saas"
#     description    = "HubSpot CRM — contacts, companies, deals"
#     icon           = "🧡"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",  "type": "password", "label": "Private App Access Token"},
#         {"name": "query",    "type": "text",     "label": "Object Type", "placeholder": "contacts, companies, deals"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             obj   = cfg.query or "contacts"
#             url   = f"https://api.hubapi.com/crm/v3/objects/{obj}"
#             headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
#             results = []
#             after   = None
#             async with httpx.AsyncClient(timeout=30) as client:
#                 while True:
#                     params = {"limit": 100}
#                     if after:
#                         params["after"] = after
#                     resp = await client.get(url, headers=headers, params=params)
#                     resp.raise_for_status()
#                     data    = resp.json()
#                     results.extend(data.get("results", []))
#                     paging  = data.get("paging", {})
#                     after   = paging.get("next", {}).get("after")
#                     if not after or len(results) >= 10000:
#                         break
#             records = [{"id": r["id"], **r.get("properties", {})} for r in results]
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class GeospatialConnector(BaseConnector):
#     source_type    = "geospatial"
#     display_name   = "Geospatial (GeoJSON/Shapefile)"
#     category       = "files"
#     description    = "GeoJSON, Shapefile, or GeoPackage spatial data"
#     icon           = "🗺️"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "file", "type": "file", "label": "Geospatial File", "accept": ".geojson,.json,.shp,.gpkg"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import geopandas as gpd
#             import io

#             if cfg.file_content:
#                 # Try GeoJSON from bytes
#                 gdf = gpd.read_file(io.BytesIO(cfg.file_content))
#             else:
#                 gdf = gpd.read_file(cfg.file_path)

#             df = pd.DataFrame(gdf.drop(columns="geometry", errors="ignore"))
#             df["geometry_wkt"] = gdf.geometry.to_wkt() if hasattr(gdf, "geometry") else ""
#             return self.ok(df.fillna(""), cfg, crs=str(gdf.crs) if hasattr(gdf, "crs") else "")
#         except ImportError:
#             return self.err("geopandas not installed. Run: pip install geopandas", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)