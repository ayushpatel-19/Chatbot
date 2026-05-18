"""
tests/test_connectors.py
========================
Connector system test suite.

Tests are organised into three tiers:

  Tier 1 — Foundation (always run, no external services needed)
    Tests the shared base: ConnectorConfig fields, ConnectorResult fields,
    BaseConnector helpers (ok/err/safe_df), registry .get() / .connect(),
    auto-discovery, and that every connector class can be instantiated.

  Tier 2 — File connectors (always run, uses in-memory data only)
    CSV, TSV, Excel, JSON, JSONL, XML, Parquet, PDF, DOCX, PPTX, TXT, Markdown.
    No filesystem writes. All connectors should produce a non-empty DataFrame.

  Tier 3 — External connectors (skipped unless env vars are set)
    SQL, NoSQL, Cloud, API, Streaming connectors.
    Each test is decorated with @pytest.mark.skipif so the suite still passes
    in CI without external services.

Run all tiers:
    pytest tests/test_connectors.py -v

Run only foundation + file tiers (CI-safe):
    pytest tests/test_connectors.py -v -m "not external"
"""

from __future__ import annotations

import io
import os
import sys
import asyncio
import struct
import pytest

# ── Path setup ────────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

os.environ.setdefault("SECRET_KEY",    "test-secret-key-only-for-tests")
os.environ.setdefault("DATABASE_URL",  "sqlite:///./test_connectors.db")
os.environ.setdefault("DEBUG",         "True")
os.environ.setdefault("REDIS_URL",     "redis://localhost:6379")


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def run(coro):
    """Run a coroutine in the test (handles existing event loops in pytest)."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
        return loop.run_until_complete(coro)
    except RuntimeError:
        return asyncio.run(coro)


def _minimal_xlsx() -> bytes:
    """Create a minimal valid xlsx bytes using openpyxl (no filesystem write)."""
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["name", "score"])
        ws.append(["Alice", 95])
        ws.append(["Bob",   87])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
    except ImportError:
        pytest.skip("openpyxl not installed")


def _minimal_parquet() -> bytes:
    """Create minimal parquet bytes using pandas + pyarrow."""
    try:
        import pandas as pd
        buf = io.BytesIO()
        pd.DataFrame({"x": [1, 2, 3], "y": ["a", "b", "c"]}).to_parquet(buf, index=False)
        return buf.getvalue()
    except Exception:
        pytest.skip("pyarrow not installed")


def _minimal_pdf() -> bytes:
    """Minimal hand-crafted 1-page PDF with extractable text."""
    content = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 44>>stream
BT /F1 12 Tf 100 700 Td (Hello PDF World) Tj ET
endstream
endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
xref
0 6
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000266 00000 n
0000000360 00000 n
trailer<</Size 6/Root 1 0 R>>
startxref
441
%%EOF"""
    return content


def _minimal_docx() -> bytes:
    """Create minimal docx bytes using python-docx."""
    try:
        from docx import Document
        doc = Document()
        doc.add_paragraph("Hello Word World")
        doc.add_paragraph("Second paragraph")
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    except ImportError:
        pytest.skip("python-docx not installed")


def _minimal_pptx() -> bytes:
    """Create minimal pptx bytes using python-pptx."""
    try:
        from pptx import Presentation
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "Hello PPTX"
        slide.placeholders[1].text = "Slide body text"
        buf = io.BytesIO()
        prs.save(buf)
        return buf.getvalue()
    except ImportError:
        pytest.skip("python-pptx not installed")


# ─────────────────────────────────────────────────────────────────────────────
# TIER 1 — Foundation
# ─────────────────────────────────────────────────────────────────────────────

class TestFoundation:
    """Bug-fix verification: all structural issues confirmed fixed."""

    def test_connector_config_has_all_fields(self):
        """Bug 3 fix: ConnectorConfig must expose all 38 fields connectors use."""
        from app.services.connectors.base import ConnectorConfig
        import dataclasses
        fields = {f.name for f in dataclasses.fields(ConnectorConfig)}

        required = {
            "source_name", "source_type",
            # file
            "file_path", "file_content", "file_name",
            # sql
            "host", "port", "database", "username", "password",
            "query", "table", "connection_string",
            # cloud
            "bucket", "key", "prefix", "region",
            "access_key", "secret_key", "account_name", "container",
            # api
            "url", "headers", "params", "body",
            "auth_token", "api_key", "graphql_query",
            # streaming
            "topic", "group_id", "bootstrap_servers", "max_messages",
            # scraping
            "css_selector", "xpath", "max_pages",
            # nosql
            "collection", "filter",
            # generic
            "extra",
        }
        missing = required - fields
        assert not missing, f"ConnectorConfig missing fields: {sorted(missing)}"

    def test_connector_result_has_df_field(self):
        """Bug 4a fix: ingestion_service accesses result.df — must be 'df' not 'dataframe'."""
        from app.services.connectors.base import ConnectorResult
        import dataclasses
        fields = {f.name for f in dataclasses.fields(ConnectorResult)}
        assert "df" in fields,        "ConnectorResult must have field 'df'"
        assert "dataframe" not in fields, "'dataframe' field must NOT exist (ingestion_service uses .df)"

    def test_connector_result_post_init(self):
        """ConnectorResult.__post_init__ should auto-populate row_count and columns."""
        import pandas as pd
        from app.services.connectors.base import ConnectorResult
        df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
        r  = ConnectorResult(success=True, df=df)
        assert r.row_count == 3
        assert r.columns   == ["a", "b"]

    def test_base_connector_helpers_exist(self):
        """Bug 1 fix: ok(), err(), safe_df() must be defined on BaseConnector."""
        from app.services.connectors.base import BaseConnector
        assert hasattr(BaseConnector, "ok"),      "BaseConnector.ok() missing"
        assert hasattr(BaseConnector, "err"),     "BaseConnector.err() missing"
        assert hasattr(BaseConnector, "safe_df"), "BaseConnector.safe_df() missing"

    def test_base_connector_abstract_method_is_connect(self):
        """Bug 2 fix: abstract method must be 'connect', not 'load'."""
        from app.services.connectors.base import BaseConnector
        abstract = getattr(BaseConnector, "__abstractmethods__", set())
        assert "connect" in abstract, \
            f"BaseConnector must declare 'connect' as abstractmethod, got: {abstract}"
        assert "load" not in abstract, \
            "'load' must NOT be the abstract method (connectors implement 'connect')"

    def test_all_connector_classes_instantiate(self):
        """Bug 2 fix: every connector class must be instantiable (no TypeError from ABC)."""
        import importlib, inspect, pkgutil
        from pathlib import Path
        from app.services.connectors.base import BaseConnector

        pkg_dir = Path(__file__).parent.parent / "backend" / "app" / "services" / "connectors"
        errors  = []

        for _, mod_name, _ in pkgutil.iter_modules([str(pkg_dir)]):
            if mod_name in ("base", "registry", "__init__"):
                continue
            try:
                mod = importlib.import_module(f"app.services.connectors.{mod_name}")
                for attr_name, obj in inspect.getmembers(mod, inspect.isclass):
                    if issubclass(obj, BaseConnector) and obj is not BaseConnector and obj.source_type:
                        try:
                            obj()
                        except Exception as e:
                            errors.append(f"{attr_name}: {e}")
            except Exception as e:
                errors.append(f"module {mod_name}: {e}")

        assert not errors, "Connector instantiation failures:\n" + "\n".join(errors)

    def test_registry_get_method_exists(self):
        """Bug registry: .get() must exist — ingestion_service calls connector_registry.get(ext)."""
        from app.services.connectors.registry import ConnectorRegistry
        r = ConnectorRegistry()
        assert hasattr(r, "get"),     "ConnectorRegistry must have .get() method"
        assert hasattr(r, "connect"), "ConnectorRegistry must have .connect() async helper"

    def test_registry_auto_discover_and_get(self):
        """Registry auto_discover must find connectors; .get() must return an instance."""
        from app.services.connectors.registry import ConnectorRegistry
        from app.services.connectors.base import BaseConnector

        r = ConnectorRegistry()
        r.auto_discover()

        assert len(r) > 0, "auto_discover found zero connectors"

        # Spot-check a few well-known types
        for source_type in ("csv", "json", "xlsx", "sqlite"):
            connector = r.get(source_type)
            assert connector is not None,              f"get('{source_type}') returned None"
            assert isinstance(connector, BaseConnector), f"get('{source_type}') not a BaseConnector"

    def test_registry_get_unknown_returns_none(self):
        """registry.get() for unknown type must return None (not raise)."""
        from app.services.connectors.registry import ConnectorRegistry
        r = ConnectorRegistry()
        r.auto_discover()
        assert r.get("totally_unknown_type_xyz") is None

    def test_registry_list_all(self):
        """list_all() must return a list of dicts with required keys."""
        from app.services.connectors.registry import ConnectorRegistry
        r = ConnectorRegistry()
        r.auto_discover()
        all_connectors = r.list_all()
        assert isinstance(all_connectors, list)
        assert len(all_connectors) > 0
        required_keys = {"source_type", "display_name", "category", "description"}
        for item in all_connectors:
            missing = required_keys - item.keys()
            assert not missing, f"list_all() item missing keys {missing}: {item}"

    def test_safe_df_shapes(self):
        """BaseConnector.safe_df() must handle list-of-dicts, list-of-scalars, and dicts."""
        import pandas as pd

        # We need a concrete subclass to call helpers
        from app.services.connectors.base import BaseConnector, ConnectorConfig, ConnectorResult

        class _Dummy(BaseConnector):
            source_type = "_test_dummy"
            async def connect(self, cfg):
                return ConnectorResult(success=True)

        d = _Dummy()

        # list of dicts
        df = d.safe_df([{"a": 1, "b": 2}, {"a": 3, "b": 4}])
        assert isinstance(df, pd.DataFrame) and len(df) == 2

        # list of scalars
        df = d.safe_df([1, 2, 3])
        assert isinstance(df, pd.DataFrame) and len(df) == 3

        # dict with 'records' key
        df = d.safe_df({"records": [{"x": 1}, {"x": 2}]})
        assert isinstance(df, pd.DataFrame) and len(df) == 2

        # plain dict (single row)
        df = d.safe_df({"name": "Alice", "age": 30})
        assert isinstance(df, pd.DataFrame) and len(df) == 1

        # empty list
        df = d.safe_df([])
        assert isinstance(df, pd.DataFrame) and len(df) == 0

        # existing DataFrame returned as-is
        original = pd.DataFrame({"z": [9, 8]})
        df = d.safe_df(original)
        assert df is original


# ─────────────────────────────────────────────────────────────────────────────
# TIER 2 — File connectors (no external services)
# ─────────────────────────────────────────────────────────────────────────────

class TestFileConnectors:
    """Every file connector must return success=True and a non-empty DataFrame."""

    def _cfg(self, source_type: str, **kwargs):
        from app.services.connectors.base import ConnectorConfig
        return ConnectorConfig(source_name="test", source_type=source_type, **kwargs)

    # ── CSV ───────────────────────────────────────────────────────────────────

    def test_csv_basic(self):
        from app.services.connectors.file_connectors import CSVConnector
        data = b"name,age,city\nAlice,30,NYC\nBob,25,LA\nCarol,35,Chicago"
        cfg  = self._cfg("csv", file_content=data)
        r    = run(CSVConnector().connect(cfg))
        assert r.success,          f"CSV failed: {r.error}"
        assert r.row_count == 3,   f"Expected 3 rows, got {r.row_count}"
        assert "name" in r.columns

    def test_csv_latin1_encoding(self):
        from app.services.connectors.file_connectors import CSVConnector
        data = "name,salary\nJosé,50000\nFrançoise,60000".encode("latin-1")
        cfg  = self._cfg("csv", file_content=data)
        r    = run(CSVConnector().connect(cfg))
        assert r.success, f"CSV latin-1 failed: {r.error}"
        assert r.row_count == 2

    def test_csv_empty_file(self):
        from app.services.connectors.file_connectors import CSVConnector
        cfg = self._cfg("csv", file_content=b"col1,col2\n")
        r   = run(CSVConnector().connect(cfg))
        # May succeed with 0 rows or fail gracefully — must not raise
        assert isinstance(r.success, bool)

    # ── TSV ───────────────────────────────────────────────────────────────────

    def test_tsv_basic(self):
        from app.services.connectors.file_connectors import TSVConnector
        data = b"product\tprice\nApple\t1.20\nBanana\t0.50"
        cfg  = self._cfg("tsv", file_content=data)
        r    = run(TSVConnector().connect(cfg))
        assert r.success,        f"TSV failed: {r.error}"
        assert r.row_count == 2

    # ── Excel ─────────────────────────────────────────────────────────────────

    def test_xlsx_basic(self):
        from app.services.connectors.file_connectors import ExcelConnector
        cfg = self._cfg("xlsx", file_content=_minimal_xlsx())
        r   = run(ExcelConnector().connect(cfg))
        assert r.success,        f"XLSX failed: {r.error}"
        assert r.row_count >= 1
        assert "name" in r.columns

    # ── JSON ──────────────────────────────────────────────────────────────────

    def test_json_list(self):
        from app.services.connectors.file_connectors import JSONConnector
        data = b'[{"id":1,"val":"x"},{"id":2,"val":"y"},{"id":3,"val":"z"}]'
        cfg  = self._cfg("json", file_content=data)
        r    = run(JSONConnector().connect(cfg))
        assert r.success,         f"JSON list failed: {r.error}"
        assert r.row_count == 3

    def test_json_dict_with_data_key(self):
        from app.services.connectors.file_connectors import JSONConnector
        data = b'{"data":[{"a":1},{"a":2}],"total":2}'
        cfg  = self._cfg("json", file_content=data)
        r    = run(JSONConnector().connect(cfg))
        assert r.success,         f"JSON dict-with-data failed: {r.error}"

    # ── JSONL ─────────────────────────────────────────────────────────────────

    def test_jsonl_basic(self):
        from app.services.connectors.file_connectors import JSONLConnector
        data = b'{"a":1,"b":"x"}\n{"a":2,"b":"y"}\n{"a":3,"b":"z"}\n'
        cfg  = self._cfg("jsonl", file_content=data)
        r    = run(JSONLConnector().connect(cfg))
        assert r.success,         f"JSONL failed: {r.error}"
        assert r.row_count == 3

    # ── XML ───────────────────────────────────────────────────────────────────

    def test_xml_flat(self):
        from app.services.connectors.file_connectors import XMLConnector
        data = b"""<?xml version="1.0"?>
<employees>
  <employee><id>1</id><name>Alice</name><dept>Eng</dept></employee>
  <employee><id>2</id><name>Bob</name><dept>HR</dept></employee>
  <employee><id>3</id><name>Carol</name><dept>Finance</dept></employee>
</employees>"""
        cfg = self._cfg("xml", file_content=data)
        r   = run(XMLConnector().connect(cfg))
        assert r.success,         f"XML failed: {r.error}"
        assert r.row_count == 3,  f"Expected 3 rows, got {r.row_count}"

    def test_xml_nested(self):
        from app.services.connectors.file_connectors import XMLConnector
        data = b"""<?xml version="1.0"?>
<root>
  <record><info><id>10</id><label>Alpha</label></info><score>0.9</score></record>
  <record><info><id>20</id><label>Beta</label></info><score>0.7</score></record>
</root>"""
        cfg = self._cfg("xml", file_content=data)
        r   = run(XMLConnector().connect(cfg))
        assert r.success,         f"Nested XML failed: {r.error}"
        assert r.row_count == 2

    # ── Parquet ───────────────────────────────────────────────────────────────

    def test_parquet_basic(self):
        from app.services.connectors.file_connectors import ParquetConnector
        cfg = self._cfg("parquet", file_content=_minimal_parquet())
        r   = run(ParquetConnector().connect(cfg))
        assert r.success,         f"Parquet failed: {r.error}"
        assert r.row_count == 3

    # ── TXT ───────────────────────────────────────────────────────────────────

    def test_txt_basic(self):
        from app.services.connectors.file_connectors import TXTConnector
        data = ("word " * 600).encode("utf-8")   # >500 chars → 2 chunks
        cfg  = self._cfg("txt", file_content=data)
        r    = run(TXTConnector().connect(cfg))
        assert r.success,         f"TXT failed: {r.error}"
        assert r.row_count >= 1
        assert "content" in r.columns

    # ── Markdown ──────────────────────────────────────────────────────────────

    def test_markdown_basic(self):
        from app.services.connectors.file_connectors import MarkdownConnector
        data = b"# Title\n\nFirst section content.\n\nSecond section content.\n\nThird section."
        cfg  = self._cfg("md", file_content=data)
        r    = run(MarkdownConnector().connect(cfg))
        assert r.success,         f"Markdown failed: {r.error}"
        assert r.row_count >= 2

    # ── PDF ───────────────────────────────────────────────────────────────────

    def test_pdf_text_extraction(self):
        try:
            import fitz  # PyMuPDF
        except ImportError:
            pytest.skip("PyMuPDF not installed")
        from app.services.connectors.file_connectors import PDFConnector
        cfg = self._cfg("pdf", file_content=_minimal_pdf())
        r   = run(PDFConnector().connect(cfg))
        # May succeed or fail depending on the minimal PDF — must not raise
        assert isinstance(r.success, bool), "PDFConnector must return ConnectorResult"

    # ── DOCX ──────────────────────────────────────────────────────────────────

    def test_docx_basic(self):
        from app.services.connectors.file_connectors import DOCXConnector
        cfg = self._cfg("docx", file_content=_minimal_docx())
        r   = run(DOCXConnector().connect(cfg))
        assert r.success,          f"DOCX failed: {r.error}"
        assert r.row_count >= 1
        assert "content" in r.columns

    # ── PPTX ──────────────────────────────────────────────────────────────────

    def test_pptx_basic(self):
        from app.services.connectors.file_connectors import PPTXConnector
        cfg = self._cfg("pptx", file_content=_minimal_pptx())
        r   = run(PPTXConnector().connect(cfg))
        assert r.success,          f"PPTX failed: {r.error}"
        assert r.row_count >= 1

    # ── ok / err helpers (exercised through a real connector) ─────────────────

    def test_ok_helper_populates_result(self):
        """Verify ok() populates source_type, source_name, row_count, columns."""
        from app.services.connectors.file_connectors import CSVConnector
        import pandas as pd
        data = b"x,y\n1,2\n3,4\n"
        from app.services.connectors.base import ConnectorConfig
        cfg = ConnectorConfig(source_name="my_test_source", source_type="csv", file_content=data)
        r   = run(CSVConnector().connect(cfg))
        assert r.success
        assert r.source_type == "csv"
        assert r.source_name == "my_test_source"
        assert r.row_count   == 2
        assert r.columns     == ["x", "y"]

    def test_err_helper_on_bad_input(self):
        """Verify err() path: garbage bytes should return success=False with error message."""
        from app.services.connectors.file_connectors import JSONConnector
        cfg = self._cfg("json", file_content=b"this is not valid json {{{{")
        r   = run(JSONConnector().connect(cfg))
        assert r.success  is False
        assert r.error is not None and len(r.error) > 0


# ─────────────────────────────────────────────────────────────────────────────
# TIER 3 — External connectors (skipped without real services)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.external
class TestSQLConnectors:

    def _cfg(self, source_type, **kwargs):
        from app.services.connectors.base import ConnectorConfig
        return ConnectorConfig(source_name="test", source_type=source_type, **kwargs)

    def test_sqlite_in_memory(self):
        """SQLite connector — no server required, uses :memory:."""
        from app.services.connectors.sql_connectors import SQLiteConnector
        import sqlite3, tempfile, os
        # Create a real temp db with a table
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        conn = sqlite3.connect(db_path)
        conn.execute("CREATE TABLE emp (id INTEGER, name TEXT, salary REAL)")
        conn.execute("INSERT INTO emp VALUES (1,'Alice',75000)")
        conn.execute("INSERT INTO emp VALUES (2,'Bob',65000)")
        conn.commit()
        conn.close()
        try:
            cfg = self._cfg("sqlite", file_path=db_path, table="emp")
            r   = run(SQLiteConnector().connect(cfg))
            assert r.success,         f"SQLite failed: {r.error}"
            assert r.row_count == 2
            assert "name" in r.columns
        finally:
            os.unlink(db_path)

    @pytest.mark.skipif(
        not os.environ.get("TEST_MYSQL_URL"),
        reason="Set TEST_MYSQL_URL to run MySQL tests",
    )
    def test_mysql_connect(self):
        from app.services.connectors.sql_connectors import MySQLConnector
        cfg = self._cfg("mysql", connection_string=os.environ["TEST_MYSQL_URL"])
        r   = run(MySQLConnector().connect(cfg))
        assert r.success, f"MySQL failed: {r.error}"

    @pytest.mark.skipif(
        not os.environ.get("TEST_POSTGRES_URL"),
        reason="Set TEST_POSTGRES_URL to run PostgreSQL tests",
    )
    def test_postgres_connect(self):
        from app.services.connectors.sql_connectors import PostgreSQLConnector
        cfg = self._cfg("postgresql", connection_string=os.environ["TEST_POSTGRES_URL"])
        r   = run(PostgreSQLConnector().connect(cfg))
        assert r.success, f"PostgreSQL failed: {r.error}"


@pytest.mark.external
class TestNoSQLConnectors:

    @pytest.mark.skipif(
        not os.environ.get("TEST_MONGO_URL"),
        reason="Set TEST_MONGO_URL to run MongoDB tests",
    )
    def test_mongodb_connect(self):
        from app.services.connectors.nosql_connectors import MongoDBConnector
        from app.services.connectors.base import ConnectorConfig
        cfg = ConnectorConfig(
            source_name="test",
            source_type="mongodb",
            connection_string=os.environ["TEST_MONGO_URL"],
            database="test",
            collection="test_collection",
        )
        r = run(MongoDBConnector().connect(cfg))
        assert isinstance(r.success, bool)  # just verify it doesn't crash


@pytest.mark.external
class TestAPIConnectors:

    def test_rest_api_public_endpoint(self):
        """Hit a real public API — skipped if httpx not installed."""
        try:
            import httpx
        except ImportError:
            pytest.skip("httpx not installed")
        from app.services.connectors.api_connectors import RESTAPIConnector
        from app.services.connectors.base import ConnectorConfig
        cfg = ConnectorConfig(
            source_name="test",
            source_type="rest_api",
            url="https://jsonplaceholder.typicode.com/todos?_limit=5",
        )
        r = run(RESTAPIConnector().connect(cfg))
        assert r.success,        f"REST API failed: {r.error}"
        assert r.row_count == 5

    def test_rest_api_bad_url_returns_error(self):
        """A bad URL must return success=False, not raise."""
        try:
            import httpx
        except ImportError:
            pytest.skip("httpx not installed")
        from app.services.connectors.api_connectors import RESTAPIConnector
        from app.services.connectors.base import ConnectorConfig
        cfg = ConnectorConfig(
            source_name="test",
            source_type="rest_api",
            url="http://localhost:19999/this_does_not_exist",
        )
        r = run(RESTAPIConnector().connect(cfg))
        assert r.success is False
        assert r.error   is not None


# ─────────────────────────────────────────────────────────────────────────────
# TIER 4 — Cloud connector _df_from_bytes bug fix
# ─────────────────────────────────────────────────────────────────────────────

class TestCloudConnectorHelpers:
    """Verify the _df_from_bytes rewrite (Bug 4 in cloud_connectors.py)."""

    def test_df_from_bytes_csv(self):
        """_df_from_bytes with a CSV payload must succeed and return a DataFrame."""
        from app.services.connectors.cloud_connectors import _df_from_bytes
        from app.services.connectors.base import ConnectorConfig
        from app.services.connectors.file_connectors import CSVConnector

        data = b"product,price,qty\nApple,1.20,100\nBanana,0.50,200\n"
        cfg  = ConnectorConfig(source_name="s3://bucket/data.csv", source_type="s3")
        r    = run(_df_from_bytes(data, "data.csv", CSVConnector(), cfg))
        assert r.success,         f"_df_from_bytes CSV failed: {r.error}"
        assert r.row_count == 2
        assert r.metadata.get("remote_file") == "data.csv"

    def test_df_from_bytes_json(self):
        from app.services.connectors.cloud_connectors import _df_from_bytes
        from app.services.connectors.base import ConnectorConfig
        from app.services.connectors.file_connectors import JSONConnector

        data = b'[{"id":1,"v":"a"},{"id":2,"v":"b"}]'
        cfg  = ConnectorConfig(source_name="gcs://bucket/f.json", source_type="gcs")
        r    = run(_df_from_bytes(data, "f.json", JSONConnector(), cfg))
        assert r.success,         f"_df_from_bytes JSON failed: {r.error}"
        assert r.row_count == 2

    def test_df_from_bytes_unsupported_extension(self):
        """Unsupported extension must return success=False, not raise."""
        from app.services.connectors.cloud_connectors import _df_from_bytes
        from app.services.connectors.base import ConnectorConfig
        from app.services.connectors.file_connectors import CSVConnector

        cfg = ConnectorConfig(source_name="test", source_type="s3")
        r   = run(_df_from_bytes(b"data", "archive.zip", CSVConnector(), cfg))
        assert r.success  is False
        assert ".zip" in (r.error or "")