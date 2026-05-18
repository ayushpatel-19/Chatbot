# # connectors/missing_connectors.py
# """
# Additional connectors to complete full coverage:
# OneDrive, HBase (standalone), Google PubSub, Hadoop HDFS,
# IoT/Telemetry, Clickstream, RAG Document Store,
# SAP ERP, Workday HR, QuickBooks, Tableau, LinkedIn, Reddit,
# Azure Data Lake, Generic Embedding Store, Knowledge Graph (RDF)
# """
# from __future__ import annotations

# import io
# import json
# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)


# # ══════════════════════════════════════════════════════════════════════════════
# #  CLOUD — OneDrive / Azure Data Lake
# # ══════════════════════════════════════════════════════════════════════════════

# class OneDriveConnector(BaseConnector):
#     source_type    = "onedrive"
#     display_name   = "OneDrive / SharePoint"
#     category       = "cloud"
#     description    = "Microsoft OneDrive and SharePoint file storage"
#     icon           = "🟦"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "auth_token",  "type": "password", "label": "Access Token (OAuth2)"},
#         {"name": "key",         "type": "text",     "label": "File Path or Item ID"},
#         {"name": "extra",       "type": "textarea", "label": 'Config JSON (tenant_id, client_id, client_secret, drive_id)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             token = cfg.auth_token
#             extra = cfg.extra or {}

#             # If no token but client credentials provided, fetch one
#             if not token and extra.get("client_id"):
#                 async with httpx.AsyncClient() as client:
#                     resp = await client.post(
#                         f"https://login.microsoftonline.com/{extra['tenant_id']}/oauth2/v2.0/token",
#                         data={
#                             "grant_type":    "client_credentials",
#                             "client_id":     extra["client_id"],
#                             "client_secret": extra["client_secret"],
#                             "scope":         "https://graph.microsoft.com/.default",
#                         }
#                     )
#                     token = resp.json().get("access_token")

#             headers   = {"Authorization": f"Bearer {token}"}
#             drive_id  = extra.get("drive_id", "me/drive")

#             async with httpx.AsyncClient(timeout=30) as client:
#                 if cfg.key:
#                     # Download file
#                     meta_resp = await client.get(
#                         f"https://graph.microsoft.com/v1.0/{drive_id}/items/{cfg.key}",
#                         headers=headers
#                     )
#                     meta = meta_resp.json()
#                     dl_url = meta.get("@microsoft.graph.downloadUrl")
#                     if not dl_url:
#                         return self.err("Could not get download URL", cfg)
#                     file_resp = await client.get(dl_url)
#                     filename  = meta.get("name", cfg.key)

#                     from .cloud_connectors import _df_from_bytes
#                     return _df_from_bytes(file_resp.content, filename, self, cfg)
#                 else:
#                     # List files
#                     list_resp = await client.get(
#                         f"https://graph.microsoft.com/v1.0/{drive_id}/root/children",
#                         headers=headers
#                     )
#                     items   = list_resp.json().get("value", [])
#                     records = [{"name": i["name"], "id": i["id"],
#                                 "size": i.get("size", 0),
#                                 "type": "folder" if "folder" in i else "file"} for i in items]
#                     return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class AzureDataLakeConnector(BaseConnector):
#     source_type    = "azure_datalake"
#     display_name   = "Azure Data Lake (ADLS Gen2)"
#     category       = "cloud"
#     description    = "Azure Data Lake Storage Gen2"
#     icon           = "🌊"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "connection_string", "type": "text",     "label": "Connection String"},
#         {"name": "extra",             "type": "textarea", "label": 'Config JSON (filesystem, path)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from azure.storage.filedatalake import DataLakeServiceClient
#             extra     = cfg.extra or {}
#             client    = DataLakeServiceClient.from_connection_string(cfg.connection_string)
#             fs_client = client.get_file_system_client(extra.get("filesystem", "default"))
#             path      = extra.get("path", "")

#             if path:
#                 file_client = fs_client.get_file_client(path)
#                 data        = file_client.download_file().readall()
#                 from .cloud_connectors import _df_from_bytes
#                 return _df_from_bytes(data, path, self, cfg)
#             else:
#                 paths   = list(fs_client.get_paths())
#                 records = [{"name": p.name, "is_directory": p.is_directory,
#                             "size": p.content_length} for p in paths]
#                 return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("azure-storage-file-datalake not installed. Run: pip install azure-storage-file-datalake", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  NoSQL — HBase (standalone)
# # ══════════════════════════════════════════════════════════════════════════════

# class HBaseConnector(BaseConnector):
#     source_type    = "hbase"
#     display_name   = "Apache HBase"
#     category       = "nosql"
#     description    = "Apache HBase wide-column store (via Thrift/REST)"
#     icon           = "🏛️"
#     requires_auth  = False
#     supports_query = True
#     config_fields  = [
#         {"name": "host",     "type": "text",   "label": "HBase REST Host", "placeholder": "localhost"},
#         {"name": "port",     "type": "number", "label": "REST Port",       "placeholder": "8080"},
#         {"name": "table",    "type": "text",   "label": "Table Name"},
#         {"name": "query",    "type": "text",   "label": "Row Prefix Filter (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import base64

#             base = f"http://{cfg.host or 'localhost'}:{cfg.port or 8080}"
#             table = cfg.table or "default"
#             headers = {"Accept": "application/json"}

#             async with httpx.AsyncClient(timeout=30) as client:
#                 url  = f"{base}/{table}/scanner"
#                 body = {"maxVersions": 1}
#                 if cfg.query:
#                     body["startRow"] = base64.b64encode(cfg.query.encode()).decode()

#                 r      = await client.post(url, json=body, headers=headers)
#                 scanner_url = r.headers.get("location", "")

#                 records = []
#                 while True:
#                     rows_resp = await client.get(f"{scanner_url}", headers=headers)
#                     if rows_resp.status_code == 204:
#                         break
#                     data = rows_resp.json()
#                     for row in data.get("Row", []):
#                         rec = {"_rowkey": base64.b64decode(row["key"]).decode(errors="replace")}
#                         for cell in row.get("Cell", []):
#                             col   = base64.b64decode(cell["column"]).decode(errors="replace")
#                             value = base64.b64decode(cell["$"]).decode(errors="replace")
#                             rec[col] = value
#                         records.append(rec)
#                     if len(records) >= 10000:
#                         break

#                 await client.delete(scanner_url, headers=headers)

#             return self.ok(pd.DataFrame(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  STREAMING — Google PubSub
# # ══════════════════════════════════════════════════════════════════════════════

# class GooglePubSubConnector(BaseConnector):
#     source_type    = "pubsub"
#     display_name   = "Google Cloud Pub/Sub"
#     category       = "streaming"
#     description    = "Google Cloud Pub/Sub event streaming"
#     icon           = "📨"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",      "type": "textarea", "label": "Service Account JSON"},
#         {"name": "database",     "type": "text",     "label": "GCP Project ID"},
#         {"name": "topic",        "type": "text",     "label": "Subscription Name"},
#         {"name": "max_messages", "type": "number",   "label": "Max Messages", "placeholder": "1000"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from google.cloud import pubsub_v1
#             from google.oauth2 import service_account

#             creds = service_account.Credentials.from_service_account_info(
#                 json.loads(cfg.api_key),
#                 scopes=["https://www.googleapis.com/auth/cloud-platform"]
#             ) if cfg.api_key else None

#             subscriber    = pubsub_v1.SubscriberClient(credentials=creds)
#             subscription  = f"projects/{cfg.database}/subscriptions/{cfg.topic}"
#             max_m         = cfg.max_messages or 1000

#             records = []
#             response = subscriber.pull(
#                 request={"subscription": subscription, "max_messages": min(max_m, 1000)}
#             )

#             ack_ids = []
#             for msg in response.received_messages:
#                 try:
#                     data = json.loads(msg.message.data.decode())
#                     rec  = data if isinstance(data, dict) else {"value": str(data)}
#                 except Exception:
#                     rec  = {"value": msg.message.data.decode(errors="replace")}
#                 rec["_message_id"]    = msg.message.message_id
#                 rec["_publish_time"]  = str(msg.message.publish_time)
#                 records.append(rec)
#                 ack_ids.append(msg.ack_id)

#             if ack_ids:
#                 subscriber.acknowledge(request={"subscription": subscription, "ack_ids": ack_ids})

#             subscriber.close()
#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("google-cloud-pubsub not installed. Run: pip install google-cloud-pubsub", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  HADOOP HDFS
# # ══════════════════════════════════════════════════════════════════════════════

# class HDFSConnector(BaseConnector):
#     source_type    = "hdfs"
#     display_name   = "Hadoop HDFS"
#     category       = "warehouse"
#     description    = "Hadoop Distributed File System"
#     icon           = "🐘"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "host",     "type": "text",   "label": "NameNode Host", "placeholder": "localhost"},
#         {"name": "port",     "type": "number", "label": "WebHDFS Port",  "placeholder": "9870"},
#         {"name": "username", "type": "text",   "label": "Username"},
#         {"name": "key",      "type": "text",   "label": "HDFS File Path", "placeholder": "/user/data/file.parquet"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             base_url = f"http://{cfg.host or 'localhost'}:{cfg.port or 9870}/webhdfs/v1"
#             path     = cfg.key or "/"
#             params   = {"op": "LISTSTATUS"}
#             if cfg.username:
#                 params["user.name"] = cfg.username

#             async with httpx.AsyncClient(timeout=30) as client:
#                 if cfg.key and "." in cfg.key.split("/")[-1]:
#                     # It's a file — open and read
#                     open_params = {"op": "OPEN", **({} if not cfg.username else {"user.name": cfg.username})}
#                     resp = await client.get(f"{base_url}{path}", params=open_params, follow_redirects=True)
#                     resp.raise_for_status()
#                     from .cloud_connectors import _df_from_bytes
#                     return _df_from_bytes(resp.content, cfg.key.split("/")[-1], self, cfg)
#                 else:
#                     # List directory
#                     resp    = await client.get(f"{base_url}{path}", params=params)
#                     resp.raise_for_status()
#                     items   = resp.json().get("FileStatuses", {}).get("FileStatus", [])
#                     records = [{"path": f"{path}/{i['pathSuffix']}", "type": i["type"],
#                                 "length": i["length"], "replication": i["replication"]} for i in items]
#                     return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  IoT / TELEMETRY / CLICKSTREAM
# # ══════════════════════════════════════════════════════════════════════════════

# class IoTDeviceConnector(BaseConnector):
#     source_type    = "iot_telemetry"
#     display_name   = "IoT / Sensor Telemetry"
#     category       = "observability"
#     description    = "IoT device data via InfluxDB, TimescaleDB, or CSV export"
#     icon           = "📡"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "InfluxDB URL",  "placeholder": "http://localhost:8086"},
#         {"name": "auth_token", "type": "password", "label": "InfluxDB Token"},
#         {"name": "database",   "type": "text",     "label": "Org / Bucket",  "placeholder": "myorg/mybucket"},
#         {"name": "query",      "type": "textarea", "label": "Flux Query",
#          "placeholder": 'from(bucket:"sensors") |> range(start: -1h)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             url   = cfg.url or "http://localhost:8086"
#             parts = (cfg.database or "myorg/mybucket").split("/")
#             org   = parts[0]

#             query = cfg.query or f'from(bucket:"{parts[1] if len(parts) > 1 else "default"}") |> range(start: -1h) |> limit(n: 10000)'

#             async with httpx.AsyncClient(timeout=30) as client:
#                 resp = await client.post(
#                     f"{url}/api/v2/query?org={org}",
#                     headers={
#                         "Authorization": f"Token {cfg.auth_token or ''}",
#                         "Content-Type": "application/vnd.flux",
#                         "Accept": "application/csv",
#                     },
#                     content=query,
#                 )
#                 resp.raise_for_status()

#             df = pd.read_csv(io.StringIO(resp.text), comment="#")
#             df = df[[c for c in df.columns if not c.startswith("_") or c in ("_time","_value","_measurement","_field")]]
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class ClickstreamConnector(BaseConnector):
#     source_type    = "clickstream"
#     display_name   = "Clickstream / Event Tracking"
#     category       = "observability"
#     description    = "Web/app clickstream events — Mixpanel, Amplitude, Segment, raw JSON"
#     icon           = "🖱️"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "Export API URL"},
#         {"name": "api_key",    "type": "password", "label": "API Key / Secret"},
#         {"name": "query",      "type": "text",     "label": "Event Name Filter (optional)"},
#         {"name": "extra",      "type": "textarea", "label": 'Config JSON (platform: mixpanel|amplitude|segment|raw, from_date, to_date)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import base64
#             extra    = cfg.extra or {}
#             platform = extra.get("platform", "raw")

#             async with httpx.AsyncClient(timeout=60) as client:
#                 if platform == "mixpanel":
#                     creds = base64.b64encode(f"{cfg.api_key}:".encode()).decode()
#                     resp  = await client.get(
#                         "https://data.mixpanel.com/api/2.0/export/",
#                         headers={"Authorization": f"Basic {creds}"},
#                         params={"from_date": extra.get("from_date",""), "to_date": extra.get("to_date",""),
#                                 "event": cfg.query or ""}
#                     )
#                 elif platform == "amplitude":
#                     resp = await client.get(
#                         "https://amplitude.com/api/2/events/segmentation",
#                         auth=(cfg.api_key.split(":")[0], cfg.api_key.split(":")[1] if ":" in (cfg.api_key or "") else ""),
#                         params={"e": json.dumps({"event_type": cfg.query or "any"}),
#                                 "start": extra.get("from_date",""), "end": extra.get("to_date","")}
#                     )
#                 else:
#                     resp = await client.get(cfg.url, headers={"Authorization": f"Bearer {cfg.api_key}"})

#                 resp.raise_for_status()
#                 try:
#                     data = resp.json()
#                     df   = self.safe_df(data)
#                 except Exception:
#                     # JSONL format (Mixpanel exports)
#                     records = [json.loads(l) for l in resp.text.splitlines() if l.strip()]
#                     df      = pd.json_normalize(records)

#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class MobileAppTelemetryConnector(BaseConnector):
#     source_type    = "mobile_telemetry"
#     display_name   = "Mobile App Telemetry"
#     category       = "observability"
#     description    = "Firebase Analytics, Crashlytics, or custom mobile event export"
#     icon           = "📱"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",  "type": "textarea", "label": "Service Account JSON (Firebase)"},
#         {"name": "database", "type": "text",     "label": "Firebase Project ID"},
#         {"name": "query",    "type": "textarea", "label": "BigQuery SQL (Firebase exports to BQ)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         # Firebase Analytics data lives in BigQuery — delegate
#         from .streaming_connectors import BigQueryConnector
#         return await BigQueryConnector().connect(cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  VECTOR / RAG / KNOWLEDGE GRAPH
# # ══════════════════════════════════════════════════════════════════════════════

# class RAGDocumentStoreConnector(BaseConnector):
#     source_type    = "rag_store"
#     display_name   = "RAG Document Store"
#     category       = "vector_db"
#     description    = "LangChain / LlamaIndex / custom RAG document stores"
#     icon           = "📚"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "url",   "type": "text", "label": "Store API URL or Directory Path"},
#         {"name": "extra", "type": "textarea", "label": 'Config JSON (backend: chroma|qdrant|milvus|local, collection)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             extra   = cfg.extra or {}
#             backend = extra.get("backend", "chroma")

#             if backend == "chroma":
#                 import chromadb
#                 client     = chromadb.PersistentClient(path=cfg.url or "./chroma_db")
#                 collection = client.get_or_create_collection(extra.get("collection", "documents"))
#                 result     = collection.get(include=["documents", "metadatas"])
#                 records    = []
#                 for doc, meta in zip(result["documents"] or [], result["metadatas"] or []):
#                     rec = {"content": doc}
#                     rec.update(meta or {})
#                     records.append(rec)
#                 return self.ok(pd.DataFrame(records).fillna("") if records else pd.DataFrame(), cfg)

#             elif backend == "qdrant":
#                 import httpx
#                 async with httpx.AsyncClient(timeout=20) as client:
#                     resp = await client.post(
#                         f"{cfg.url}/collections/{extra.get('collection','docs')}/points/scroll",
#                         json={"limit": 10000, "with_payload": True}
#                     )
#                     points = resp.json().get("result", {}).get("points", [])
#                 records = [{"id": p["id"], **p.get("payload", {})} for p in points]
#                 return self.ok(pd.json_normalize(records).fillna(""), cfg)

#             elif backend == "milvus":
#                 from pymilvus import connections, Collection
#                 host_port = (cfg.url or "localhost:19530").split(":")
#                 connections.connect(host=host_port[0], port=int(host_port[1]) if len(host_port) > 1 else 19530)
#                 col     = Collection(extra.get("collection", "documents"))
#                 col.load()
#                 results = col.query(expr="pk >= 0", limit=10000, output_fields=["*"])
#                 return self.ok(pd.DataFrame(results).fillna(""), cfg)
#             else:
#                 return self.err(f"Unknown backend: {backend}. Use: chroma|qdrant|milvus", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class KnowledgeGraphConnector(BaseConnector):
#     source_type    = "knowledge_graph"
#     display_name   = "Knowledge Graph (RDF/SPARQL)"
#     category       = "vector_db"
#     description    = "RDF triple stores via SPARQL — Stardog, GraphDB, Apache Jena, Wikidata"
#     icon           = "🕸️"
#     requires_auth  = False
#     supports_query = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "SPARQL Endpoint", "placeholder": "http://localhost:7200/repositories/myrepo"},
#         {"name": "username",   "type": "text",     "label": "Username (optional)"},
#         {"name": "password",   "type": "password", "label": "Password (optional)"},
#         {"name": "query",      "type": "textarea", "label": "SPARQL Query",
#          "placeholder": "SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 100"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             sparql = cfg.query or "SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 1000"
#             headers = {"Accept": "application/sparql-results+json"}
#             auth    = (cfg.username, cfg.password) if cfg.username else None

#             async with httpx.AsyncClient(timeout=30) as client:
#                 resp = await client.post(
#                     cfg.url,
#                     data={"query": sparql},
#                     headers=headers,
#                     auth=auth,
#                 )
#                 resp.raise_for_status()

#             data    = resp.json()
#             vars_   = data["head"]["vars"]
#             records = []
#             for binding in data["results"]["bindings"]:
#                 rec = {v: binding.get(v, {}).get("value", "") for v in vars_}
#                 records.append(rec)

#             return self.ok(pd.DataFrame(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  ERP / HR / FINANCIAL / BI
# # ══════════════════════════════════════════════════════════════════════════════

# class SAPERPConnector(BaseConnector):
#     source_type    = "sap_erp"
#     display_name   = "SAP ERP / S4HANA"
#     category       = "saas"
#     description    = "SAP ERP via OData / REST APIs"
#     icon           = "🏭"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "SAP System URL",  "placeholder": "https://your-sap.example.com"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "query",      "type": "text",     "label": "OData Entity",    "placeholder": "API_BUSINESS_PARTNER/A_BusinessPartner"},
#         {"name": "params",     "type": "textarea", "label": "OData Params JSON", "placeholder": '{"$top": "1000", "$format": "json"}'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             entity   = cfg.query or "API_SALES_ORDER_SRV/A_SalesOrder"
#             params   = json.loads(cfg.params) if isinstance(cfg.params, str) and cfg.params else {}
#             params.setdefault("$format", "json")
#             params.setdefault("$top", "1000")

#             url = f"{cfg.url.rstrip('/')}/sap/opu/odata/sap/{entity}"

#             async with httpx.AsyncClient(timeout=30) as client:
#                 resp = await client.get(
#                     url,
#                     auth=(cfg.username, cfg.password),
#                     params=params,
#                     headers={"Accept": "application/json"},
#                 )
#                 resp.raise_for_status()

#             data    = resp.json()
#             records = data.get("d", {}).get("results", [data.get("d", data)])
#             if isinstance(records, dict):
#                 records = [records]
#             df = pd.json_normalize(records).fillna("")
#             return self.ok(df, cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class WorkdayHRConnector(BaseConnector):
#     source_type    = "workday"
#     display_name   = "Workday HCM / HR"
#     category       = "saas"
#     description    = "Workday HR data via REST / RaaS reports"
#     icon           = "👔"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "url",      "type": "text",     "label": "Workday RaaS Report URL"},
#         {"name": "username", "type": "text",     "label": "Username (ISU)"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "query",    "type": "text",     "label": "Report Name (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             url = cfg.url  # Full RaaS URL like https://wd2.myworkday.com/ccx/service/customreport2/...
#             async with httpx.AsyncClient(timeout=60) as client:
#                 resp = await client.get(
#                     url + ("?format=json" if "?" not in url else "&format=json"),
#                     auth=(cfg.username, cfg.password),
#                 )
#                 resp.raise_for_status()

#             data    = resp.json()
#             # Workday RaaS format: {"Report_Entry": [...]}
#             records = data.get("Report_Entry", data.get("data", [data]))
#             if isinstance(records, dict):
#                 records = [records]
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class QuickBooksConnector(BaseConnector):
#     source_type    = "quickbooks"
#     display_name   = "QuickBooks"
#     category       = "saas"
#     description    = "QuickBooks Online accounting via OAuth2 API"
#     icon           = "💰"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "auth_token", "type": "password", "label": "OAuth2 Access Token"},
#         {"name": "extra",      "type": "textarea", "label": 'Config JSON (realm_id, entity: Invoice|Customer|Account|Bill|...)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             extra   = cfg.extra or {}
#             realm   = extra.get("realm_id", "")
#             entity  = extra.get("entity", "Invoice")
#             query   = cfg.query or f"SELECT * FROM {entity} MAXRESULTS 1000"

#             async with httpx.AsyncClient(timeout=30) as client:
#                 resp = await client.get(
#                     f"https://quickbooks.api.intuit.com/v3/company/{realm}/query",
#                     headers={
#                         "Authorization": f"Bearer {cfg.auth_token}",
#                         "Accept":        "application/json",
#                     },
#                     params={"query": query, "minorversion": "65"},
#                 )
#                 resp.raise_for_status()

#             data     = resp.json().get("QueryResponse", {})
#             # Data is under entity name: {"Invoice": [...], "totalCount": N}
#             records  = data.get(entity, [])
#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class TableauConnector(BaseConnector):
#     source_type    = "tableau"
#     display_name   = "Tableau"
#     category       = "saas"
#     description    = "Tableau Server / Tableau Cloud — extract workbook data via REST API"
#     icon           = "📊"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "Tableau Server URL", "placeholder": "https://your.tableau.com"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "extra",      "type": "textarea", "label": 'Config JSON (site_id, datasource_id or view_id)'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             extra    = cfg.extra or {}
#             base_url = cfg.url.rstrip("/")

#             async with httpx.AsyncClient(timeout=30) as client:
#                 # Sign in
#                 sign_in = await client.post(
#                     f"{base_url}/api/3.21/auth/signin",
#                     json={"credentials": {
#                         "name": cfg.username, "password": cfg.password,
#                         "site": {"contentUrl": extra.get("site_id", "")}
#                     }},
#                     headers={"Accept": "application/json"},
#                 )
#                 sign_in.raise_for_status()
#                 token   = sign_in.json()["credentials"]["token"]
#                 site_id = sign_in.json()["credentials"]["site"]["id"]
#                 auth_headers = {"x-tableau-auth": token, "Accept": "application/json"}

#                 if extra.get("datasource_id"):
#                     # List views for datasource
#                     resp = await client.get(
#                         f"{base_url}/api/3.21/sites/{site_id}/datasources/{extra['datasource_id']}",
#                         headers=auth_headers
#                     )
#                     data    = resp.json().get("datasource", {})
#                     records = [{"id": data.get("id"), "name": data.get("name"),
#                                 "contentUrl": data.get("contentUrl"), "type": data.get("type")}]
#                 else:
#                     # List all datasources
#                     resp    = await client.get(f"{base_url}/api/3.21/sites/{site_id}/datasources",
#                                                headers=auth_headers)
#                     records = resp.json().get("datasources", {}).get("datasource", [])

#                 return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  SOCIAL MEDIA (additional)
# # ══════════════════════════════════════════════════════════════════════════════

# class RedditConnector(BaseConnector):
#     source_type    = "reddit"
#     display_name   = "Reddit"
#     category       = "social"
#     description    = "Reddit posts and comments via Pushshift or official API"
#     icon           = "🟠"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",    "type": "text",     "label": "Client ID"},
#         {"name": "auth_token", "type": "password", "label": "Client Secret"},
#         {"name": "query",      "type": "text",     "label": "Subreddit or Search Query", "placeholder": "r/datascience"},
#         {"name": "max_messages","type": "number",  "label": "Max Posts", "placeholder": "100"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx
#             import base64

#             auth    = base64.b64encode(f"{cfg.api_key}:{cfg.auth_token}".encode()).decode()
#             headers = {"Authorization": f"Basic {auth}", "User-Agent": "AI-Ingestion/1.0"}

#             async with httpx.AsyncClient(timeout=30) as client:
#                 # Get token
#                 token_resp = await client.post(
#                     "https://www.reddit.com/api/v1/access_token",
#                     headers=headers,
#                     data={"grant_type": "client_credentials"}
#                 )
#                 token   = token_resp.json().get("access_token", "")
#                 api_hdr = {"Authorization": f"Bearer {token}", "User-Agent": "AI-Ingestion/1.0"}

#                 subreddit = cfg.query.lstrip("r/") if cfg.query else "all"
#                 resp      = await client.get(
#                     f"https://oauth.reddit.com/r/{subreddit}/hot.json",
#                     headers=api_hdr,
#                     params={"limit": min(cfg.max_messages or 100, 100)},
#                 )
#                 posts = resp.json().get("data", {}).get("children", [])
#                 records = [p["data"] for p in posts]

#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class LinkedInConnector(BaseConnector):
#     source_type    = "linkedin"
#     display_name   = "LinkedIn"
#     category       = "social"
#     description    = "LinkedIn company/person data via LinkedIn API"
#     icon           = "💼"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "auth_token", "type": "password", "label": "OAuth2 Access Token"},
#         {"name": "query",      "type": "text",     "label": "Endpoint", "placeholder": "me, companies/{id}/updates, jobs"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import httpx

#             endpoint = cfg.query or "me"
#             async with httpx.AsyncClient(timeout=20) as client:
#                 resp = await client.get(
#                     f"https://api.linkedin.com/v2/{endpoint}",
#                     headers={
#                         "Authorization": f"Bearer {cfg.auth_token}",
#                         "X-Restli-Protocol-Version": "2.0.0",
#                     }
#                 )
#                 resp.raise_for_status()

#             data    = resp.json()
#             records = data.get("elements", [data])
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("httpx not installed. Run: pip install httpx", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)
