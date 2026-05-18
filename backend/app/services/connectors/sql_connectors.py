# from __future__ import annotations
# import re
# # connectors/sql_connectors.py
# """
# SQL Database Connectors:
# MySQL, PostgreSQL, SQLite, SQL Server, Oracle, MariaDB
# """

# import logging

# import pandas as pd

# from .base import BaseConnector, ConnectorConfig, ConnectorResult

# logger = logging.getLogger(__name__)

# CATEGORY = "database"


# def _build_sqlalchemy_url(driver: str, cfg: ConnectorConfig) -> str:
#     """Build a SQLAlchemy connection URL."""
#     if cfg.connection_string:
#         return cfg.connection_string
#     host = cfg.host or "localhost"
#     port = f":{cfg.port}" if cfg.port else ""
#     user = cfg.username or ""
#     pwd  = f":{cfg.password}" if cfg.password else ""
#     db   = f"/{cfg.database}" if cfg.database else ""
#     auth = f"{user}{pwd}@" if user else ""
#     return f"{driver}://{auth}{host}{port}{db}"


# CONNECT_TIMEOUT = 20   # seconds — hard deadline for the entire connect+query


# def _get_our_ip() -> str:
#     """Best-effort: get the outbound IP this server uses to reach the internet/LAN."""
#     import socket
#     try:
#         s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
#         s.connect(("8.8.8.8", 80))
#         ip = s.getsockname()[0]
#         s.close()
#         return ip
#     except Exception:
#         return "this server's IP"


# def _tcp_reachable(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
#     """Quick TCP-level probe. Returns (reachable, error_message)."""
#     import socket
#     try:
#         sock = socket.create_connection((host, int(port)), timeout=timeout)
#         sock.close()
#         return True, ""
#     except socket.timeout:
#         return False, "timeout"
#     except ConnectionRefusedError:
#         return False, "refused"
#     except OSError as e:
#         return False, str(e)


# def _sql_connect_sync(cfg: ConnectorConfig, url: str, connector: BaseConnector) -> ConnectorResult:
#     """
#     Synchronous SQL connection — runs in a ThreadPoolExecutor thread.
#     """
#     try:
#         import sqlalchemy as sa

#         host = cfg.host or "localhost"
#         port = cfg.port or 5432

#         # ── Layer 1: fast TCP probe — fail in <6s instead of hanging forever ──
#         reachable, tcp_err = _tcp_reachable(host, port, timeout=5.0)
#         if not reachable:
#             our_ip = _get_our_ip()

#             if tcp_err == "refused":
#                 # Port is open but nothing listening — DB not running
#                 msg = (
#                     f"Connection refused at {host}:{port}.\n\n"
#                     f"The host is reachable but nothing is listening on port {port}.\n\n"
#                     f"On the database machine ({host}), check:\n"
#                     f"  1. The database service is running\n"
#                     f"  2. It is listening on port {port} (not a different port)\n"
#                     f"  3. It is listening on 0.0.0.0, not just 127.0.0.1\n\n"
#                     f"For PostgreSQL — edit postgresql.conf:\n"
#                     f"     listen_addresses = '*'\n"
#                     f"  Then restart: sudo systemctl restart postgresql"
#                 )
#             else:
#                 # Port is not reachable at all — firewall or wrong IP
#                 msg = (
#                     f"Cannot reach {host}:{port} — connection timed out.\n\n"
#                     f"This server ({our_ip}) cannot connect to the database.\n\n"
#                     f"On the database machine ({host}), the owner must:\n\n"
#                     f"  1. Open port {port} in the firewall:\n"
#                     f"       sudo firewall-cmd --add-port={port}/tcp --permanent\n"
#                     f"       sudo firewall-cmd --reload\n"
#                     f"       # or for ufw:\n"
#                     f"       sudo ufw allow {port}/tcp\n\n"
#                     f"  2. Allow this server to connect (PostgreSQL):\n"
#                     f"       Add to pg_hba.conf:\n"
#                     f"       host  all  all  {our_ip}/32  md5\n"
#                     f"       Then: sudo systemctl reload postgresql\n\n"
#                     f"  3. Make PostgreSQL listen on all interfaces (postgresql.conf):\n"
#                     f"       listen_addresses = '*'\n"
#                     f"       Then: sudo systemctl restart postgresql"
#                 )
#             return connector.err(msg, cfg)

#         # ── Layer 2: driver-level connect timeout ─────────────────────────────
#         connect_args: dict = {}
#         url_lower = url.lower()
#         if "postgresql" in url_lower or "postgres" in url_lower:
#             connect_args["connect_timeout"] = CONNECT_TIMEOUT
#         elif "mysql" in url_lower or "mariadb" in url_lower:
#             connect_args["connect_timeout"] = CONNECT_TIMEOUT
#         elif "mssql" in url_lower:
#             connect_args["timeout"] = CONNECT_TIMEOUT

#         engine = sa.create_engine(
#             url,
#             connect_args=connect_args,
#             pool_timeout=CONNECT_TIMEOUT,
#             pool_pre_ping=True,
#         )
#         with engine.connect() as conn:
#             if cfg.query:
#                 # #59 — Only permit SELECT statements; reject DDL/DML that
#                 # could drop tables or exfiltrate data via UNION injection.
#                 _q_stripped = re.sub(r"/\*.*?\*/", "", cfg.query, flags=re.DOTALL)
#                 _q_stripped = re.sub(r"--[^\n]*", "", _q_stripped)
#                 _first_word = _q_stripped.strip().split()[0].upper() if _q_stripped.strip() else ""
#                 if _first_word not in ("SELECT", "WITH", "EXPLAIN"):
#                     raise ValueError(
#                         f"Only SELECT queries are allowed. Got: {_first_word!r}"
#                     )
#                 df = pd.read_sql(cfg.query, conn)
#             elif cfg.table:
#                 df = pd.read_sql_table(cfg.table, conn)
#             else:
#                 inspector = sa.inspect(engine)
#                 tables    = inspector.get_table_names()
#                 df        = pd.DataFrame({"table_name": tables})
#         engine.dispose()
#         return connector.ok(df.fillna(""), cfg)
#     except ImportError:
#         return connector.err("sqlalchemy not installed. Run: pip install sqlalchemy", cfg)
#     except Exception as e:
#         err_str = str(e)
#         host    = cfg.host or "localhost"
#         port    = cfg.port or 5432
#         our_ip  = _get_our_ip()

#         # Provide specific guidance based on error type
#         if "password authentication failed" in err_str or "authentication failed" in err_str:
#             msg = f"Authentication failed for user '{cfg.username}'.\n\nCheck that the username and password are correct."
#         elif "pg_hba.conf" in err_str or "no pg_hba.conf entry" in err_str:
#             msg = (
#                 f"The database server rejected this connection (pg_hba.conf).\n\n"
#                 f"On the database machine ({host}), add this line to pg_hba.conf:\n"
#                 f"  host  all  all  {our_ip}/32  md5\n\n"
#                 f"Then reload: sudo systemctl reload postgresql"
#             )
#         elif "database" in err_str and "does not exist" in err_str:
#             msg = f"Database '{cfg.database}' does not exist on {host}.\n\nCheck the database name."
#         elif "relation" in err_str and "does not exist" in err_str:
#             msg = f"Table '{cfg.table}' does not exist in database '{cfg.database}'.\n\nCheck the table name."
#         else:
#             msg = err_str
#         return connector.err(msg, cfg)


# async def _sql_connect(cfg: ConnectorConfig, url: str, connector: BaseConnector) -> ConnectorResult:
#     """Async wrapper with hard asyncio deadline."""
#     import asyncio
#     loop = asyncio.get_running_loop()
#     try:
#         return await asyncio.wait_for(
#             loop.run_in_executor(None, _sql_connect_sync, cfg, url, connector),
#             timeout=CONNECT_TIMEOUT + 5,
#         )
#     except asyncio.TimeoutError:
#         host   = cfg.host or "localhost"
#         port   = cfg.port or 5432
#         our_ip = _get_our_ip()
#         return connector.err(
#             f"Connection timed out after {CONNECT_TIMEOUT}s.\n\n"
#             f"The TCP connection to {host}:{port} succeeded but the database "
#             f"did not respond.\n\n"
#             f"On the database machine ({host}), check:\n"
#             f"  • pg_hba.conf allows connections from {our_ip}\n"
#             f"  • The database name '{cfg.database}' is correct\n"
#             f"  • The credentials are correct",
#             cfg,
#         )


# # ── MySQL ─────────────────────────────────────────────────────────────────────

# class MySQLConnector(BaseConnector):
#     source_type    = "mysql"
#     display_name   = "MySQL"
#     category       = CATEGORY
#     description    = "MySQL / Aurora database"
#     icon           = "🐬"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",       "type": "text",     "label": "Host",      "placeholder": "localhost"},
#         {"name": "port",       "type": "number",   "label": "Port",      "placeholder": "3306"},
#         {"name": "database",   "type": "text",     "label": "Database"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "table",      "type": "text",     "label": "Table (or leave blank to list tables)"},
#         {"name": "query",      "type": "textarea", "label": "Custom SQL Query (optional)"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             url = _build_sqlalchemy_url("mysql+pymysql", cfg)
#             return await _sql_connect(cfg, url, self)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── PostgreSQL ────────────────────────────────────────────────────────────────

# class PostgreSQLConnector(BaseConnector):
#     source_type    = "postgresql"
#     display_name   = "PostgreSQL"
#     category       = CATEGORY
#     description    = "PostgreSQL / Supabase / Aurora Postgres"
#     icon           = "🐘"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",       "type": "text",     "label": "Host",      "placeholder": "localhost"},
#         {"name": "port",       "type": "number",   "label": "Port",      "placeholder": "5432"},
#         {"name": "database",   "type": "text",     "label": "Database"},
#         {"name": "username",   "type": "text",     "label": "Username"},
#         {"name": "password",   "type": "password", "label": "Password"},
#         {"name": "table",      "type": "text",     "label": "Table"},
#         {"name": "query",      "type": "textarea", "label": "Custom SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             url = _build_sqlalchemy_url("postgresql+psycopg2", cfg)
#             return await _sql_connect(cfg, url, self)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── SQLite ────────────────────────────────────────────────────────────────────

# class SQLiteConnector(BaseConnector):
#     source_type    = "sqlite"
#     display_name   = "SQLite"
#     category       = CATEGORY
#     description    = "SQLite database file"
#     icon           = "🗃️"
#     requires_auth  = False
#     supports_query = True
#     config_fields  = [
#         {"name": "file",   "type": "file",     "label": "SQLite File",  "accept": ".db,.sqlite,.sqlite3"},
#         {"name": "table",  "type": "text",     "label": "Table name"},
#         {"name": "query",  "type": "textarea", "label": "Custom SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             import sqlite3
#             db_path = cfg.file_path or ":memory:"

#             if cfg.file_content:
#                 import tempfile
#                 tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
#                 tmp.write(cfg.file_content)
#                 tmp.close()
#                 db_path = tmp.name

#             conn = sqlite3.connect(db_path)
#             if cfg.query:
#                 df = pd.read_sql_query(cfg.query, conn)
#             elif cfg.table:
#                 # #60 — Sanitise table name: strip everything except
#                 # alphanumerics and underscores to prevent SQL injection.
#                 _safe_table = re.sub(r"[^a-zA-Z0-9_]", "", cfg.table)
#                 if not _safe_table:
#                     raise ValueError("Invalid table name")
#                 df = pd.read_sql_query(f"SELECT * FROM {_safe_table}", conn)
#             else:
#                 df = pd.read_sql_query(
#                     "SELECT name as table_name FROM sqlite_master WHERE type='table'", conn
#                 )
#             conn.close()
#             return self.ok(df.fillna(""), cfg)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── SQL Server ────────────────────────────────────────────────────────────────

# class SQLServerConnector(BaseConnector):
#     source_type    = "mssql"
#     display_name   = "SQL Server"
#     category       = CATEGORY
#     description    = "Microsoft SQL Server / Azure SQL"
#     icon           = "🏢"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",     "type": "text",     "label": "Host",     "placeholder": "localhost"},
#         {"name": "port",     "type": "number",   "label": "Port",     "placeholder": "1433"},
#         {"name": "database", "type": "text",     "label": "Database"},
#         {"name": "username", "type": "text",     "label": "Username"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "table",    "type": "text",     "label": "Table"},
#         {"name": "query",    "type": "textarea", "label": "Custom SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             url = _build_sqlalchemy_url("mssql+pyodbc", cfg)
#             if not cfg.connection_string:
#                 url += "?driver=ODBC+Driver+17+for+SQL+Server"
#             return await _sql_connect(cfg, url, self)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── Oracle ────────────────────────────────────────────────────────────────────

# class OracleConnector(BaseConnector):
#     source_type    = "oracle"
#     display_name   = "Oracle DB"
#     category       = CATEGORY
#     description    = "Oracle Database"
#     icon           = "🔴"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",     "type": "text",     "label": "Host"},
#         {"name": "port",     "type": "number",   "label": "Port",     "placeholder": "1521"},
#         {"name": "database", "type": "text",     "label": "Service Name / SID"},
#         {"name": "username", "type": "text",     "label": "Username"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "query",    "type": "textarea", "label": "Custom SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             url = _build_sqlalchemy_url("oracle+cx_oracle", cfg)
#             return await _sql_connect(cfg, url, self)
#         except Exception as e:
#             return self.err(str(e), cfg)


# # ── MariaDB ───────────────────────────────────────────────────────────────────

# class MariaDBConnector(BaseConnector):
#     source_type    = "mariadb"
#     display_name   = "MariaDB"
#     category       = CATEGORY
#     description    = "MariaDB / Percona database"
#     icon           = "🐬"
#     requires_auth  = True
#     supports_query = True
#     config_fields  = [
#         {"name": "host",     "type": "text",     "label": "Host",     "placeholder": "localhost"},
#         {"name": "port",     "type": "number",   "label": "Port",     "placeholder": "3306"},
#         {"name": "database", "type": "text",     "label": "Database"},
#         {"name": "username", "type": "text",     "label": "Username"},
#         {"name": "password", "type": "password", "label": "Password"},
#         {"name": "query",    "type": "textarea", "label": "Custom SQL Query"},
#     ]

#     async def connect(self, cfg: ConnectorConfig) -> ConnectorResult:
#         try:
#             url = _build_sqlalchemy_url("mariadb+pymysql", cfg)
#             return await _sql_connect(cfg, url, self)
#         except Exception as e:
#             return self.err(str(e), cfg)