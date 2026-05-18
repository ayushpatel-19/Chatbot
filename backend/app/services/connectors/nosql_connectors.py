# # connectors/nosql_connectors.py
# """
# NoSQL / Non-relational database connectors:
# MongoDB, CouchDB, Redis, DynamoDB, Cassandra, HBase, Neo4j, ArangoDB
# """
# from __future__ import annotations

# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)
# CATEGORY = "nosql"


# # ── MongoDB ───────────────────────────────────────────────────────────────────

# class MongoDBConnector(BaseConnector):
#     source_type    = "mongodb"
#     display_name   = "MongoDB"
#     category       = CATEGORY
#     description    = "MongoDB document database"
#     icon           = "🍃"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "connection_string", "type": "text",     "label": "Connection String", "placeholder": "mongodb://localhost:27017"},
#         {"name": "database",          "type": "text",     "label": "Database"},
#         {"name": "collection",        "type": "text",     "label": "Collection"},
#         {"name": "query",             "type": "textarea", "label": "Filter Query (JSON)", "placeholder": '{"status": "active"}'},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         """
#         FIX: pymongo's MongoClient is synchronous — calling it directly in async
#         blocked the event loop. Offloaded to a thread pool via run_in_executor.
#         """
#         import asyncio
#         loop = asyncio.get_running_loop()
#         return await loop.run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from pymongo import MongoClient
#             uri    = cfg.connection_string or f"mongodb://{cfg.host or 'localhost'}:{cfg.port or 27017}"
#             client = MongoClient(uri)
#             db     = client[cfg.database]
#             col    = db[cfg.collection or "default"]

#             query_filter = {}
#             if cfg.query:
#                 import json
#                 query_filter = json.loads(cfg.query)
#             elif cfg.filter:
#                 query_filter = cfg.filter

#             limit   = cfg.extra.get("limit", 10000)
#             records = list(col.find(query_filter).limit(limit))

#             client.close()

#             # Strip Mongo ObjectId
#             for r in records:
#                 r.pop("_id", None)

#             if not records:
#                 return self.err("No documents found", cfg)

#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("pymongo not installed. Run: pip install pymongo", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── CouchDB ───────────────────────────────────────────────────────────────────

# class CouchDBConnector(BaseConnector):
#     source_type    = "couchdb"
#     display_name   = "CouchDB"
#     category       = CATEGORY
#     description    = "Apache CouchDB document store"
#     icon           = "🛋️"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "URL",      "placeholder": "http://localhost:5984"},
#         {"name": "database",   "type": "text",     "label": "Database"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import couchdb
#             url     = cfg.url or f"http://{cfg.host or 'localhost'}:{cfg.port or 5984}"
#             if cfg.username and cfg.password:
#                 server = couchdb.Server(url)
#                 server.resource.credentials = (cfg.username, cfg.password)
#             else:
#                 server = couchdb.Server(url)
#             db      = server[cfg.database]
#             records = [dict(row.doc) for row in db.view("_all_docs", include_docs=True)]
#             for r in records:
#                 r.pop("_id", None)
#                 r.pop("_rev", None)
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("couchdb not installed. Run: pip install couchdb", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Redis ─────────────────────────────────────────────────────────────────────

# class RedisConnector(BaseConnector):
#     source_type    = "redis"
#     display_name   = "Redis"
#     category       = CATEGORY
#     description    = "Redis key-value store — scans keys matching a pattern"
#     icon           = "🔴"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "host",       "type": "text",     "label": "Host",    "placeholder": "localhost"},
#         {"name": "port",       "type": "number",   "label": "Port",    "placeholder": "6379"},
#         {"name": "password",   "type": "password", "label": "Password (optional)"},
#         {"name": "query",      "type": "text",     "label": "Key Pattern", "placeholder": "*"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import redis
#             r       = redis.Redis(
#                 host=cfg.host or "localhost",
#                 port=cfg.port or 6379,
#                 password=cfg.password or None,
#                 decode_responses=True,
#             )
#             pattern  = cfg.query or "*"
#             keys     = list(r.scan_iter(pattern, count=10000))
#             records  = []
#             for key in keys[:10000]:
#                 ktype = r.type(key)
#                 if ktype == "string":
#                     records.append({"key": key, "type": ktype, "value": r.get(key)})
#                 elif ktype == "hash":
#                     records.append({"key": key, "type": ktype, **r.hgetall(key)})
#                 elif ktype == "list":
#                     records.append({"key": key, "type": ktype, "value": str(r.lrange(key, 0, -1))})
#                 else:
#                     records.append({"key": key, "type": ktype, "value": ""})
#             r.close()
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("redis not installed. Run: pip install redis", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── DynamoDB ──────────────────────────────────────────────────────────────────

# class DynamoDBConnector(BaseConnector):
#     source_type    = "dynamodb"
#     display_name   = "DynamoDB"
#     category       = CATEGORY
#     description    = "Amazon DynamoDB — scan or query a table"
#     icon           = "⚡"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "access_key", "type": "text",     "label": "AWS Access Key ID"},
#         {"name": "secret_key", "type": "password", "label": "AWS Secret Access Key"},
#         {"name": "region",     "type": "text",     "label": "Region",  "placeholder": "us-east-1"},
#         {"name": "table",      "type": "text",     "label": "Table Name"},
#         {"name": "query",      "type": "textarea", "label": "FilterExpression (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import boto3
#             dynamodb = boto3.resource(
#                 "dynamodb",
#                 region_name=cfg.region or "us-east-1",
#                 aws_access_key_id=cfg.access_key,
#                 aws_secret_access_key=cfg.secret_key,
#             )
#             table   = dynamodb.Table(cfg.table)
#             result  = table.scan()
#             items   = result.get("Items", [])
#             while "LastEvaluatedKey" in result:
#                 result = table.scan(ExclusiveStartKey=result["LastEvaluatedKey"])
#                 items.extend(result.get("Items", []))
#             return self.ok(pd.json_normalize(items).fillna(""), cfg)
#         except ImportError:
#             return self.err("boto3 not installed. Run: pip install boto3", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Cassandra ─────────────────────────────────────────────────────────────────

# class CassandraConnector(BaseConnector):
#     source_type    = "cassandra"
#     display_name   = "Cassandra / HBase"
#     category       = CATEGORY
#     description    = "Apache Cassandra wide-column store"
#     icon           = "👁️"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",       "type": "text",     "label": "Contact Points",  "placeholder": "localhost"},
#         {"name": "port",       "type": "number",   "label": "Port",            "placeholder": "9042"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "database",   "type": "text",     "label": "Keyspace"},
#         {"name": "query",      "type": "textarea", "label": "CQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from cassandra.cluster import Cluster
#             from cassandra.auth import PlainTextAuthProvider

#             auth = PlainTextAuthProvider(cfg.username or "", cfg.password or "") \
#                    if cfg.username else None
#             cluster  = Cluster([cfg.host or "localhost"], port=cfg.port or 9042, auth_provider=auth)
#             session  = cluster.connect(cfg.database)

#             if cfg.query:
#                 # #78 — Validate that the CQL query is a SELECT statement.
#                 # Raw cfg.query execution allows arbitrary CQL including
#                 # DROP TABLE, TRUNCATE, or data-exfiltration via COPY.
#                 import re as _re
#                 _q_clean = _re.sub(r"/\*.*?\*/", "", cfg.query, flags=_re.DOTALL)
#                 _q_clean = _re.sub(r"--[^\n]*", "", _q_clean)
#                 _first   = _q_clean.strip().split()[0].upper() if _q_clean.strip() else ""
#                 if _first not in ("SELECT",):
#                     cluster.shutdown()
#                     return self.err(
#                         f"Only SELECT queries are allowed in CQL. Got: {_first!r}", cfg
#                     )
#                 cql = cfg.query
#             elif cfg.table:
#                 # #78 — Sanitise the table name to [keyspace.]table_name format.
#                 # f"SELECT * FROM {cfg.table}" with a value like
#                 # "users; TRUNCATE users; --" executes two statements.
#                 import re as _re
#                 # Allow: letters, digits, underscores, and a single dot (keyspace.table)
#                 _safe_table = _re.sub(r"[^a-zA-Z0-9_.]", "", cfg.table)
#                 if not _safe_table:
#                     cluster.shutdown()
#                     return self.err("Invalid table name", cfg)
#                 cql = f"SELECT * FROM {_safe_table} LIMIT 10000"
#             else:
#                 cluster.shutdown()
#                 return self.err("Either query or table must be provided", cfg)

#             rows     = session.execute(cql)
#             records  = [dict(row._asdict()) for row in rows]
#             cluster.shutdown()
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("cassandra-driver not installed. Run: pip install cassandra-driver", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Neo4j ─────────────────────────────────────────────────────────────────────

# class Neo4jConnector(BaseConnector):
#     source_type    = "neo4j"
#     display_name   = "Neo4j"
#     category       = CATEGORY
#     description    = "Neo4j graph database — runs Cypher queries"
#     icon           = "🕸️"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "url",      "type": "text",     "label": "Bolt URL", "placeholder": "bolt://localhost:7687"},
#         {"name": "username", "type": "text",     "label": "Username", "placeholder": "neo4j"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "query",    "type": "textarea", "label": "Cypher Query", "placeholder": "MATCH (n) RETURN n LIMIT 100"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from neo4j import GraphDatabase
#             uri    = cfg.url or f"bolt://{cfg.host or 'localhost'}:{cfg.port or 7687}"
#             driver = GraphDatabase.driver(uri, auth=(cfg.username or "neo4j", cfg.password or ""))
#             cypher = cfg.query or "MATCH (n) RETURN n LIMIT 1000"
#             with driver.session() as session:
#                 result  = session.run(cypher)
#                 records = [dict(r) for r in result]
#             driver.close()
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("neo4j not installed. Run: pip install neo4j", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── ArangoDB ──────────────────────────────────────────────────────────────────

# class ArangoDBConnector(BaseConnector):
#     source_type    = "arangodb"
#     display_name   = "ArangoDB"
#     category       = CATEGORY
#     description    = "ArangoDB multi-model database"
#     icon           = "🕸️"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "url",        "type": "text",     "label": "URL",      "placeholder": "http://localhost:8529"},
#         {"name": "database",   "type": "text",     "label": "Database", "placeholder": "_system"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "collection", "type": "text",     "label": "Collection"},
#         {"name": "query",      "type": "textarea", "label": "AQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         import asyncio
#         return await asyncio.get_running_loop().run_in_executor(None, self._connect_sync, cfg)

#     def _connect_sync(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from arango import ArangoClient
#             client   = ArangoClient(hosts=cfg.url or "http://localhost:8529")
#             db       = client.db(cfg.database or "_system", username=cfg.username or "root",
#                                  password=cfg.password or "")
#             if cfg.query:
#                 cursor  = db.aql.execute(cfg.query)
#                 records = list(cursor)
#             else:
#                 col     = db.collection(cfg.collection)
#                 records = list(col.all())
#             return self.ok(pd.json_normalize(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("python-arango not installed. Run: pip install python-arango", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)