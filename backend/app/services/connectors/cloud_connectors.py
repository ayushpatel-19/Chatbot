# # connectors/cloud_connectors.py
# """
# Cloud Storage Connectors:
# AWS S3, Google Cloud Storage, Azure Blob, Dropbox, Google Drive, OneDrive
# """
# from __future__ import annotations

# import io
# import logging
# from pathlib import Path

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# # #83 — Never log full service account JSON (contains private key).
# # This helper replaces the key material with "[redacted]" in any log output.
# def _redact_cfg(cfg) -> str:
#     """Return a safe string representation of ConnectorConfig for logging."""
#     try:
#         import dataclasses, json
#         d = {k: ("[redacted]" if k in ("api_key", "auth_token", "password") else v)
#              for k, v in vars(cfg).items() if v is not None}
#         return json.dumps(d, default=str)
#     except Exception:
#         return "<ConnectorConfig>"



# logger = logging.getLogger(__name__)
# CATEGORY = "cloud"


# async def _df_from_bytes(
#     data: bytes,
#     filename: str,
#     connector: BaseConnector,
#     cfg: ConnectorConfig,
# ) -> ConnectorResult:
#     """
#     Detect file format from filename extension and parse bytes into a DataFrame.

#     FIX: Previous version had a nested async def that shadowed the outer
#     function and referenced 'result' before assignment (NameError). Rewritten
#     as a proper async function that awaits the file connector directly.
#     """
#     from .file_connectors import (
#         CSVConnector, ExcelConnector, JSONConnector, ParquetConnector,
#         JSONLConnector, XMLConnector, YAMLConnector,
#     )

#     ext = Path(filename).suffix.lower().lstrip(".")
#     parsers = {
#         "csv":     CSVConnector,
#         "tsv":     CSVConnector,
#         "xlsx":    ExcelConnector,
#         "xls":     ExcelConnector,
#         "json":    JSONConnector,
#         "jsonl":   JSONLConnector,
#         "parquet": ParquetConnector,
#         "xml":     XMLConnector,
#         "yaml":    YAMLConnector,
#         "yml":     YAMLConnector,
#     }
#     parser_cls = parsers.get(ext)
#     if not parser_cls:
#         return connector.err(f"Unsupported file type in cloud storage: .{ext}", cfg)

#     inner_cfg = ConnectorConfig(
#         source_name=filename,
#         source_type=ext,
#         file_content=data,
#         file_name=filename,
#     )

#     result = await parser_cls().connect(inner_cfg)
#     if result.success:
#         return connector.ok(result.df, cfg, remote_file=filename)
#     return result


# # ── AWS S3 ────────────────────────────────────────────────────────────────────

# class S3Connector(BaseConnector):
#     source_type    = "s3"
#     display_name   = "AWS S3"
#     category       = CATEGORY
#     description    = "Amazon S3 / Glacier — read files or list bucket"
#     icon           = "☁️"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "access_key", "type": "text",     "label": "AWS Access Key ID"},
#         {"name": "secret_key", "type": "password", "label": "AWS Secret Access Key"},
#         {"name": "region",     "type": "text",     "label": "Region",  "placeholder": "us-east-1"},
#         {"name": "bucket",     "type": "text",     "label": "S3 Bucket"},
#         {"name": "key",        "type": "text",     "label": "File Key / Path (leave blank to list)"},
#         {"name": "prefix",     "type": "text",     "label": "Prefix Filter"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import boto3
#             s3 = boto3.client(
#                 "s3",
#                 region_name=cfg.region or "us-east-1",
#                 aws_access_key_id=cfg.access_key,
#                 aws_secret_access_key=cfg.secret_key,
#             )
#             if cfg.key:
#                 obj  = s3.get_object(Bucket=cfg.bucket, Key=cfg.key)
#                 data = obj["Body"].read()
#                 return _df_from_bytes(data, cfg.key, self, cfg)
#             else:
#                 # List objects
#                 paginator = s3.get_paginator("list_objects_v2")
#                 pages     = paginator.paginate(Bucket=cfg.bucket, Prefix=cfg.prefix or "")
#                 objects   = []
#                 for page in pages:
#                     for obj in page.get("Contents", []):
#                         objects.append({
#                             "key":           obj["Key"],
#                             "size_bytes":    obj["Size"],
#                             "last_modified": str(obj["LastModified"]),
#                             "storage_class": obj.get("StorageClass", ""),
#                         })
#                 return self.ok(pd.DataFrame(objects), cfg)
#         except ImportError:
#             return self.err("boto3 not installed. Run: pip install boto3", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Google Cloud Storage ──────────────────────────────────────────────────────

# class GCSConnector(BaseConnector):
#     source_type    = "gcs"
#     display_name   = "Google Cloud Storage"
#     category       = CATEGORY
#     description    = "GCS bucket — read blobs or list contents"
#     icon           = "☁️"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",    "type": "textarea", "label": "Service Account JSON"},
#         {"name": "bucket",     "type": "text",     "label": "Bucket Name"},
#         {"name": "key",        "type": "text",     "label": "Blob Name (leave blank to list)"},
#         {"name": "prefix",     "type": "text",     "label": "Prefix Filter"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import json
#             from google.cloud import storage
#             from google.oauth2 import service_account

#             if cfg.api_key:
#                 creds  = service_account.Credentials.from_service_account_info(json.loads(cfg.api_key))
#                 client = storage.Client(credentials=creds)
#             else:
#                 client = storage.Client()  # Uses ADC

#             bucket = client.bucket(cfg.bucket)
#             if cfg.key:
#                 blob = bucket.blob(cfg.key)
#                 data = blob.download_as_bytes()
#                 return _df_from_bytes(data, cfg.key, self, cfg)
#             else:
#                 blobs   = client.list_blobs(cfg.bucket, prefix=cfg.prefix or "")
#                 records = [{"name": b.name, "size": b.size, "updated": str(b.updated),
#                             "content_type": b.content_type} for b in blobs]
#                 return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("google-cloud-storage not installed. Run: pip install google-cloud-storage", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Azure Blob Storage ────────────────────────────────────────────────────────

# class AzureBlobConnector(BaseConnector):
#     source_type    = "azure_blob"
#     display_name   = "Azure Blob Storage"
#     category       = CATEGORY
#     description    = "Azure Blob Storage / Data Lake"
#     icon           = "☁️"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "connection_string", "type": "text", "label": "Connection String"},
#         {"name": "container",         "type": "text", "label": "Container Name"},
#         {"name": "key",               "type": "text", "label": "Blob Name (leave blank to list)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from azure.storage.blob import BlobServiceClient
#             client    = BlobServiceClient.from_connection_string(cfg.connection_string)
#             container = client.get_container_client(cfg.container)
#             if cfg.key:
#                 blob = container.get_blob_client(cfg.key)
#                 data = blob.download_blob().readall()
#                 return _df_from_bytes(data, cfg.key, self, cfg)
#             else:
#                 records = [{"name": b.name, "size": b.size, "last_modified": str(b.last_modified),
#                             "content_type": b.content_settings.content_type} for b in container.list_blobs()]
#                 return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("azure-storage-blob not installed. Run: pip install azure-storage-blob", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Dropbox ───────────────────────────────────────────────────────────────────

# class DropboxConnector(BaseConnector):
#     source_type    = "dropbox"
#     display_name   = "Dropbox"
#     category       = CATEGORY
#     description    = "Dropbox file storage"
#     icon           = "📦"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "auth_token", "type": "password", "label": "OAuth Access Token"},
#         {"name": "key",        "type": "text",     "label": "File Path", "placeholder": "/data/myfile.csv"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import dropbox
#             dbx      = dropbox.Dropbox(cfg.auth_token)
#             if cfg.key:
#                 _, res = dbx.files_download(cfg.key)
#                 return _df_from_bytes(res.content, cfg.key, self, cfg)
#             else:
#                 entries = dbx.files_list_folder("").entries
#                 records = [{"name": e.name, "path": e.path_lower,
#                             "type": type(e).__name__} for e in entries]
#                 return self.ok(pd.DataFrame(records), cfg)
#         except ImportError:
#             return self.err("dropbox not installed. Run: pip install dropbox", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Google Drive ──────────────────────────────────────────────────────────────

# class GoogleDriveConnector(BaseConnector):
#     source_type    = "google_drive"
#     display_name   = "Google Drive"
#     category       = CATEGORY
#     description    = "Google Drive files"
#     icon           = "📁"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "api_key",    "type": "textarea", "label": "Service Account JSON"},
#         {"name": "key",        "type": "text",     "label": "File ID"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import json
#             from googleapiclient.discovery import build
#             from googleapiclient.http import MediaIoBaseDownload
#             from google.oauth2 import service_account

#             creds   = service_account.Credentials.from_service_account_info(
#                 json.loads(cfg.api_key),
#                 scopes=["https://www.googleapis.com/auth/drive.readonly"]
#             )
#             service = build("drive", "v3", credentials=creds)

#             if cfg.key:
#                 req  = service.files().get_media(fileId=cfg.key)
#                 buf  = io.BytesIO()
#                 dl   = MediaIoBaseDownload(buf, req)
#                 done = False
#                 while not done:
#                     _, done = dl.next_chunk()
#                 meta = service.files().get(fileId=cfg.key, fields="name").execute()
#                 return _df_from_bytes(buf.getvalue(), meta.get("name", cfg.key), self, cfg)
#             else:
#                 results = service.files().list(pageSize=100, fields="files(id,name,mimeType,modifiedTime)").execute()
#                 return self.ok(pd.DataFrame(results.get("files", [])), cfg)
#         except ImportError:
#             return self.err("google-api-python-client not installed. Run: pip install google-api-python-client google-auth", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)