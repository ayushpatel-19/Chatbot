# from app.services.connectors.base import BaseConnector, ConnectorConfig, ConnectorResult
# import pandas as pd

# class HBaseConnector(BaseConnector):
#     # ── Required identity ─────────────────────────────────────────────────────
#     source_type  = "hbase"           # unique key, lowercase, no spaces
#     display_name = "Apache HBase"    # shown in UI
#     category     = "nosql"           # files|database|nosql|cloud|api|streaming|warehouse|...
#     description  = "HBase wide-column store"
#     icon         = "🏛️"
#     requires_auth = True
#     supports_query = True

#     # ── UI form fields (rendered automatically) ───────────────────────────────
#     config_fields = [
#         {"name": "host",     "type": "text",     "label": "ZooKeeper Host", "placeholder": "localhost"},
#         {"name": "port",     "type": "number",   "label": "Port",           "placeholder": "2181"},
#         {"name": "table",    "type": "text",     "label": "Table Name"},
#         {"name": "query",    "type": "textarea", "label": "Row Filter (optional)"},
#     ]

#     # ── Core logic ────────────────────────────────────────────────────────────
#     async def connect(self, config: ConnectorConfig) -> ConnectorResult:
#         try:
#             import happybase   # pip install happybase
#             conn   = happybase.Connection(config.host or "localhost", port=config.port or 9090)
#             table  = conn.table(config.table)
#             rows   = []
#             for key, data in table.scan():
#                 row = {"_rowkey": key.decode()}
#                 row.update({k.decode(): v.decode() for k, v in data.items()})
#                 rows.append(row)
#             conn.close()
#             if not rows:
#                 return self.err("No rows found", config)
#             return self.ok(pd.DataFrame(rows).fillna(""), config)
#         except ImportError:
#             return self.err("happybase not installed. Run: pip install happybase", config)
#         except Exception as e:
#             return self.err(str(e), config)
