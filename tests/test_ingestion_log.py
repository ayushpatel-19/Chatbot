import pandas as pd
import os
import sys
import types


os.environ["DEBUG"] = "false"

config_module = types.ModuleType("app.config")
config_module.settings = types.SimpleNamespace(
    VECTORIZATION_WORKERS=1,
    REDIS_URL="redis://localhost:6379/0",
)
sys.modules.setdefault("app.config", config_module)

database_module = types.ModuleType("app.models.database")
database_module.SessionLocal = object
database_module.DataSource = object
sys.modules.setdefault("app.models.database", database_module)

vector_service_module = types.ModuleType("app.services.vector_service")
vector_service_module.vector_service = object()
sys.modules.setdefault("app.services.vector_service", vector_service_module)

semantic_service_module = types.ModuleType("app.services.semantic_service")
semantic_service_module.get_semantic_service = lambda: types.SimpleNamespace(embed=lambda text: [])
sys.modules.setdefault("app.services.semantic_service", semantic_service_module)

redis_module = types.ModuleType("redis")
redis_module.from_url = lambda *args, **kwargs: types.SimpleNamespace(ping=lambda: None)
sys.modules.setdefault("redis", redis_module)

from app.services.ingestion_service import IngestionService, _fast_schema_for_document
from app.services.intelligent_query_gateway import IntelligentQueryGateway


def test_parse_log_text_emits_canonical_content_for_structured_logs():
    text = "\n".join(
        [
            "2026-05-13 09:01:13 INFO [api] File saved, queuing ingestion...",
            "2026-05-13 09:01:14 ERROR [worker] Ingestion error: missing field",
            "Traceback continuation line",
        ]
    )

    df = IngestionService()._parse_log_text(text)

    assert "content" in df.columns
    assert "message" in df.columns
    assert df.loc[0, "level"] == "INFO"
    assert df.loc[1, "level"] == "ERROR"
    assert "Traceback continuation line" in df.loc[1, "content"]


def test_parse_log_text_fallback_emits_content_for_unstructured_logs():
    text = "plain boot line\nanother plain line"

    df = IngestionService()._parse_log_text(text)

    assert list(df.columns) == ["line_no", "line", "content"]
    assert df["content"].tolist() == ["plain boot line", "another plain line"]


def test_parse_xml_bytes_uses_repeated_direct_children_as_records():
    raw = b"""<?xml version="1.0"?>
<employees>
  <employee><id>1</id><name>Alice</name></employee>
  <employee><id>2</id><name>Bob</name></employee>
  <employee><id>3</id><name>Carol</name></employee>
</employees>"""

    df = IngestionService()._parse_xml_bytes(raw)

    assert len(df) == 3
    assert df["name"].tolist() == ["Alice", "Bob", "Carol"]


def test_parse_xml_bytes_handles_socrata_nested_row_wrapper():
    raw = b"""<?xml version="1.0"?>
<response>
  <row>
    <row _id="row-1" _uuid="uuid-1" _position="0" _address="https://data.ny.gov/resource/ndex-ad5r/row-1">
      <name_of_institution>Bank A</name_of_institution>
      <street_address>1 Main Street</street_address>
      <city>Albany</city>
      <zip_code>12207</zip_code>
      <county>Albany</county>
      <georeference>POINT (-73.75 42.65)</georeference>
    </row>
    <row _id="row-2" _uuid="uuid-2" _position="0" _address="https://data.ny.gov/resource/ndex-ad5r/row-2">
      <name_of_institution>Bank B</name_of_institution>
      <street_address>2 Main Street</street_address>
      <city>Buffalo</city>
      <zip_code>14202</zip_code>
      <county>Erie</county>
      <georeference>POINT (-78.87 42.88)</georeference>
    </row>
    <row _id="row-3" _uuid="uuid-3" _position="0" _address="https://data.ny.gov/resource/ndex-ad5r/row-3">
      <name_of_institution>Bank C</name_of_institution>
      <street_address>3 Main Street</street_address>
      <city>Syracuse</city>
      <zip_code>13202</zip_code>
      <county>Onondaga</county>
      <georeference>POINT (-76.14 43.04)</georeference>
    </row>
  </row>
</response>"""

    df = IngestionService()._parse_xml_bytes(raw)

    assert len(df) == 3
    assert df["name_of_institution"].tolist() == ["Bank A", "Bank B", "Bank C"]
    assert df["city"].tolist() == ["Albany", "Buffalo", "Syracuse"]
    assert df["_id"].tolist() == ["row-1", "row-2", "row-3"]


def test_document_schema_handles_log_frames_without_content_column():
    df = pd.DataFrame(
        {
            "line_no": [1, 2],
            "line": ["service started", "service stopped"],
        }
    )

    schema = _fast_schema_for_document(df, "app.log", "log")

    assert schema["is_document"] is True
    assert schema["document_format"] == "log"
    assert "line" in schema["column_semantics"]


def test_gateway_log_time_lookup_matches_time_with_colon_milliseconds():
    df = pd.DataFrame(
        [
            {
                "timestamp": "2026-05-13 22:15:29,636",
                "level": "ERROR",
                "message": "Upload failed",
                "content": "Upload failed",
            }
        ]
    )
    source = {
        "name": "app.log",
        "source_type": "log",
        "schema_info": {"document_format": "log", "is_document": True},
        "dataframe": df,
    }

    result = IntelligentQueryGateway()._try_log_time_lookup(
        "give me details for this log 22:15:29:636",
        [source],
    )

    assert result["type"] == "single_record"
    assert result["record"]["message"] == "Upload failed"
    assert result["_engine"] == "log_time_lookup"


def test_gateway_log_time_lookup_prevents_generic_name_lookup_not_found():
    source = {
        "name": "app.log",
        "source_type": "log",
        "schema_info": {"document_format": "log", "is_document": True},
        "dataframe": pd.DataFrame([{"line": "service started", "content": "service started"}]),
    }

    result = IntelligentQueryGateway()._try_log_time_lookup(
        "give me details for this log 22:15:29:636",
        [source],
    )

    assert result["type"] == "not_found"
    assert "22:15:29:636" in result["response"]
    assert result["_engine"] == "log_time_lookup_not_found"
