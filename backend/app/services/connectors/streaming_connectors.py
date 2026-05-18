# # connectors/streaming_connectors.py
# """
# Streaming / Message Queue Connectors:
# Apache Kafka, RabbitMQ, MQTT, AWS Kinesis, Google PubSub
# Data Warehouse: Snowflake, BigQuery, Redshift, Databricks, HDFS
# """
# from __future__ import annotations

# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)


# # ══════════════════════════════════════════════════════════════════════════════
# #  STREAMING / MESSAGE QUEUES
# # ══════════════════════════════════════════════════════════════════════════════

# class KafkaConnector(BaseConnector):
#     source_type    = "kafka"
#     display_name   = "Apache Kafka"
#     category       = "streaming"
#     description    = "Consume messages from a Kafka topic"
#     icon           = "⚡"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "bootstrap_servers", "type": "text",   "label": "Bootstrap Servers", "placeholder": "localhost:9092"},
#         {"name": "topic",             "type": "text",   "label": "Topic Name"},
#         {"name": "group_id",          "type": "text",   "label": "Consumer Group", "placeholder": "ai-ingestion"},
#         {"name": "max_messages",      "type": "number", "label": "Max Messages",   "placeholder": "1000"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from kafka import KafkaConsumer
#             import json

#             consumer = KafkaConsumer(
#                 cfg.topic,
#                 bootstrap_servers=cfg.bootstrap_servers or "localhost:9092",
#                 group_id=cfg.group_id or "ai-ingestion",
#                 auto_offset_reset="earliest",
#                 enable_auto_commit=False,
#                 consumer_timeout_ms=5000,
#                 value_deserializer=lambda m: m.decode("utf-8", errors="replace"),
#             )

#             records = []
#             max_msg = cfg.max_messages or 1000
#             for msg in consumer:
#                 try:
#                     val = json.loads(msg.value)
#                     if isinstance(val, dict):
#                         val["_offset"] = msg.offset
#                         val["_partition"] = msg.partition
#                         records.append(val)
#                     else:
#                         records.append({"value": str(val), "_offset": msg.offset})
#                 except Exception:
#                     records.append({"value": msg.value, "_offset": msg.offset})
#                 if len(records) >= max_msg:
#                     break
#             consumer.close()
#             return self.ok(pd.json_normalize(records).fillna(""), cfg,
#                            topic=cfg.topic, messages_read=len(records))
#         except ImportError:
#             return self.err("kafka-python not installed. Run: pip install kafka-python", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class RabbitMQConnector(BaseConnector):
#     source_type    = "rabbitmq"
#     display_name   = "RabbitMQ"
#     category       = "streaming"
#     description    = "Consume messages from a RabbitMQ queue"
#     icon           = "🐰"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "url",          "type": "text",     "label": "AMQP URL", "placeholder": "amqp://guest:guest@localhost/"},
#         {"name": "queue",        "type": "text",     "label": "Queue Name"},
#         {"name": "max_messages", "type": "number",   "label": "Max Messages", "placeholder": "1000"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import pika
#             import json

#             url    = cfg.url or f"amqp://{cfg.username or 'guest'}:{cfg.password or 'guest'}@{cfg.host or 'localhost'}/"
#             params = pika.URLParameters(url)
#             conn   = pika.BlockingConnection(params)
#             ch     = conn.channel()
#             queue  = cfg.topic or cfg.extra.get("queue", "default")
#             max_m  = cfg.max_messages or 1000

#             records = []
#             for _ in range(max_m):
#                 method, props, body = ch.basic_get(queue, auto_ack=True)
#                 if method is None:
#                     break
#                 try:
#                     val = json.loads(body)
#                     records.append(val if isinstance(val, dict) else {"value": str(val)})
#                 except Exception:
#                     records.append({"value": body.decode("utf-8", errors="replace")})

#             conn.close()
#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("pika not installed. Run: pip install pika", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class MQTTConnector(BaseConnector):
#     source_type    = "mqtt"
#     display_name   = "MQTT Broker"
#     category       = "streaming"
#     description    = "Subscribe to MQTT topics (IoT / sensor data)"
#     icon           = "📡"
#     requires_auth  = False
#     config_fields  = [
#         {"name": "host",         "type": "text",   "label": "Broker Host",  "placeholder": "localhost"},
#         {"name": "port",         "type": "number", "label": "Port",         "placeholder": "1883"},
#         {"name": "topic",        "type": "text",   "label": "Topic",        "placeholder": "sensors/#"},
#         {"name": "max_messages", "type": "number", "label": "Max Messages", "placeholder": "500"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import paho.mqtt.client as mqtt
#             import json
#             import time
#             import threading

#             records = []
#             done    = threading.Event()
#             max_m   = cfg.max_messages or 500

#             def on_message(client, userdata, msg):
#                 try:
#                     payload = json.loads(msg.payload.decode())
#                     if isinstance(payload, dict):
#                         payload["_topic"] = msg.topic
#                         records.append(payload)
#                     else:
#                         records.append({"_topic": msg.topic, "value": str(payload)})
#                 except Exception:
#                     records.append({"_topic": msg.topic, "value": msg.payload.decode("utf-8", errors="replace")})
#                 if len(records) >= max_m:
#                     done.set()

#             client = mqtt.Client()
#             if cfg.username:
#                 client.username_pw_set(cfg.username, cfg.password)
#             client.on_message = on_message
#             client.connect(cfg.host or "localhost", cfg.port or 1883, 60)
#             client.subscribe(cfg.topic or "#")
#             client.loop_start()
#             done.wait(timeout=10)
#             client.loop_stop()
#             client.disconnect()
#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("paho-mqtt not installed. Run: pip install paho-mqtt", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class KinesisConnector(BaseConnector):
#     source_type    = "kinesis"
#     display_name   = "AWS Kinesis"
#     category       = "streaming"
#     description    = "AWS Kinesis Data Streams"
#     icon           = "⚡"
#     requires_auth  = True
#     config_fields  = [
#         {"name": "access_key",   "type": "text",     "label": "AWS Access Key"},
#         {"name": "secret_key",   "type": "password", "label": "AWS Secret Key"},
#         {"name": "region",       "type": "text",     "label": "Region"},
#         {"name": "topic",        "type": "text",     "label": "Stream Name"},
#         {"name": "max_messages", "type": "number",   "label": "Max Records"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import boto3
#             import json
#             import base64

#             kinesis = boto3.client("kinesis",
#                 region_name=cfg.region or "us-east-1",
#                 aws_access_key_id=cfg.access_key,
#                 aws_secret_access_key=cfg.secret_key)

#             shards  = kinesis.list_shards(StreamName=cfg.topic)["Shards"]
#             records = []
#             max_r   = cfg.max_messages or 1000

#             for shard in shards:
#                 it = kinesis.get_shard_iterator(
#                     StreamName=cfg.topic,
#                     ShardId=shard["ShardId"],
#                     ShardIteratorType="TRIM_HORIZON",
#                 )["ShardIterator"]
#                 resp = kinesis.get_records(ShardIterator=it, Limit=min(max_r, 10000))
#                 for rec in resp["Records"]:
#                     try:
#                         data = json.loads(rec["Data"].decode())
#                         records.append(data if isinstance(data, dict) else {"value": str(data)})
#                     except Exception:
#                         records.append({"value": rec["Data"].decode("utf-8", errors="replace")})
#                 if len(records) >= max_r:
#                     break

#             return self.ok(pd.json_normalize(records).fillna("") if records else pd.DataFrame(), cfg)
#         except ImportError:
#             return self.err("boto3 not installed. Run: pip install boto3", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ══════════════════════════════════════════════════════════════════════════════
# #  DATA WAREHOUSES
# # ══════════════════════════════════════════════════════════════════════════════

# class SnowflakeConnector(BaseConnector):
#     source_type    = "snowflake"
#     display_name   = "Snowflake"
#     category       = "warehouse"
#     description    = "Snowflake cloud data warehouse"
#     icon           = "❄️"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "host",       "type": "text",     "label": "Account Identifier", "placeholder": "abc12345.us-east-1"},
#         {"name": "database",   "type": "text",     "label": "Database"},
#         {"name": "extra",      "type": "textarea", "label": "Extra JSON (warehouse, schema, role)"},
#         {"name": "query",      "type": "textarea", "label": "SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import snowflake.connector
#             extra = cfg.extra or {}
#             conn  = snowflake.connector.connect(
#                 user=cfg.username,
#                 password=cfg.password,
#                 account=cfg.host,
#                 database=cfg.database,
#                 warehouse=extra.get("warehouse"),
#                 schema=extra.get("schema", "PUBLIC"),
#                 role=extra.get("role"),
#             )
#             cur = conn.cursor()
#             cur.execute(cfg.query or f"SELECT * FROM {cfg.table} LIMIT 10000")
#             cols    = [col[0] for col in cur.description]
#             records = [dict(zip(cols, row)) for row in cur.fetchall()]
#             conn.close()
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("snowflake-connector-python not installed. Run: pip install snowflake-connector-python", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class BigQueryConnector(BaseConnector):
#     source_type    = "bigquery"
#     display_name   = "Google BigQuery"
#     category       = "warehouse"
#     description    = "Google BigQuery serverless data warehouse"
#     icon           = "🔷"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "api_key",  "type": "textarea", "label": "Service Account JSON"},
#         {"name": "database", "type": "text",     "label": "Project ID"},
#         {"name": "query",    "type": "textarea", "label": "SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import json
#             from google.cloud import bigquery
#             from google.oauth2 import service_account

#             creds  = service_account.Credentials.from_service_account_info(json.loads(cfg.api_key))
#             client = bigquery.Client(project=cfg.database, credentials=creds)
#             query  = cfg.query or f"SELECT * FROM {cfg.table} LIMIT 10000"
#             df     = client.query(query).to_dataframe()
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("google-cloud-bigquery not installed. Run: pip install google-cloud-bigquery db-dtypes", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class RedshiftConnector(BaseConnector):
#     source_type    = "redshift"
#     display_name   = "Amazon Redshift"
#     category       = "warehouse"
#     description    = "Amazon Redshift cloud data warehouse"
#     icon           = "🔴"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",     "type": "text",     "label": "Cluster Endpoint"},
#         {"name": "port",     "type": "number",   "label": "Port",     "placeholder": "5439"},
#         {"name": "database", "type": "text",     "label": "Database"},
#         {"name": "username", "type": "text",     "label": "Username"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "query",    "type": "textarea", "label": "SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import sqlalchemy as sa
#             url = f"redshift+redshift_connector://{cfg.username}:{cfg.password}@{cfg.host}:{cfg.port or 5439}/{cfg.database}"
#             engine = sa.create_engine(url)
#             with engine.connect() as conn:
#                 df = pd.read_sql(cfg.query or f"SELECT * FROM {cfg.table} LIMIT 10000", conn)
#             engine.dispose()
#             return self.ok(df.fillna(""), cfg)
#         except ImportError:
#             return self.err("redshift_connector not installed. Run: pip install redshift-connector sqlalchemy-redshift", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# class DatabricksConnector(BaseConnector):
#     source_type    = "databricks"
#     display_name   = "Databricks"
#     category       = "warehouse"
#     description    = "Databricks Lakehouse / Delta Lake"
#     icon           = "🧱"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",      "type": "text",     "label": "Workspace URL", "placeholder": "https://xxx.azuredatabricks.net"},
#         {"name": "auth_token","type": "password", "label": "Personal Access Token"},
#         {"name": "extra",     "type": "textarea", "label": "HTTP Path JSON (cluster/http_path)"},
#         {"name": "query",     "type": "textarea", "label": "SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             from databricks import sql as dbsql
#             extra    = cfg.extra or {}
#             http_path = extra.get("http_path", "")
#             with dbsql.connect(
#                 server_hostname=cfg.host.replace("https://", ""),
#                 http_path=http_path,
#                 access_token=cfg.auth_token,
#             ) as conn:
#                 with conn.cursor() as cur:
#                     cur.execute(cfg.query or f"SELECT * FROM {cfg.table} LIMIT 10000")
#                     cols    = [d[0] for d in cur.description]
#                     records = [dict(zip(cols, row)) for row in cur.fetchall()]
#             return self.ok(pd.DataFrame(records).fillna(""), cfg)
#         except ImportError:
#             return self.err("databricks-sql-connector not installed. Run: pip install databricks-sql-connector", cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)
