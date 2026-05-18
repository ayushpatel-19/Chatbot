import sys
import time
import types
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from app.services.intelligent_query_gateway import (
    IntelligentQueryGateway,
    _deterministic_pre_route,
    _resume_pending_clarification,
)
from app.services.llm_service import llm_service
from app.services.session_store import (
    get_active_query_frame,
    get_pending_clarification,
    get_pagination_state,
    set_pending_clarification,
    session_store,
)


def test_is_general_knowledge_false_for_data_aggregate():
    gateway = IntelligentQueryGateway()

    assert gateway._is_general_knowledge("What is the average customer balance?") is False


def test_deterministic_pre_route_handles_geo_missing_zip_query():
    atm_df = pd.DataFrame(
        [
            {
                "name_of_institution": "ACMG Federal Credit Union",
                "street_address": "1753 MILTON AVENUE",
                "city": "SOLVAY",
                "zip_code": "13209",
                "county": "Onondaga",
            },
            {
                "name_of_institution": "Bank United",
                "street_address": "1 MAIN ST",
                "city": "Albany",
                "zip_code": "",
                "county": "Albany",
            },
        ]
    )

    plan = _deterministic_pre_route(
        "Show ATM locations with missing zip codes",
        [{"name": "Bank-Owned ATM Locations", "dataframe": atm_df}],
    )

    assert plan is not None
    assert plan["response_type"] == "data_only"
    assert plan["query_pattern"] == "filter_retrieval"
    assert 'bank_owned_atm_locations' in plan["pandas_code"]
    assert 'zip_code' in plan["pandas_code"]


def test_session_scoped_query_detects_pagination_followup():
    gateway = IntelligentQueryGateway()

    snapshot = {
        "pagination_state": {
            "base_query": "List 5 customers from the dataset.",
            "limit": 5,
            "offset": 0,
        }
    }

    assert gateway._is_session_scoped_query("list other 5", snapshot) is True


def test_document_passage_score_prefers_content_section_over_toc():
    gateway = IntelligentQueryGateway()
    query = "say something about the history and background about the company"

    toc_text = (
        "Table of Contents History and Background........................02 "
        "Technology Stack Overview........................03"
    )
    section_text = (
        "CHAPTER 1 OVERVIEW OF THE COMPANY 1.1 HISTORY AND BACKGROUND "
        "Brightpeers is a technology-driven software solutions company "
        "specializing in Artificial Intelligence and Enterprise Software Development. "
        "Founded with the vision of making advanced AI capabilities accessible, "
        "the company focuses on practical, privacy-first systems."
    )

    assert gateway._document_query_keywords(query) == ["history", "background", "company"]
    assert gateway._document_passage_score(query, section_text) > gateway._document_passage_score(query, toc_text)


def test_document_passage_score_handles_list_of_figures_query():
    gateway = IntelligentQueryGateway()

    assert gateway._document_query_keywords("what figures are in the report") == ["figures"]
    assert gateway._document_passage_score(
        "what figures are in the report",
        "List of Figures Fig 1.1 High-Level System Architecture Fig 1.2 Technology Stack Overview",
    ) > 0


def test_source_family_routing_prefers_document_when_document_has_stronger_evidence():
    gateway = IntelligentQueryGateway()
    structured = [
        {
            "name": "companies",
            "dataframe": pd.DataFrame([{"Company": "Brightpeers", "Status": "Active"}]),
            "schema_info": {},
        }
    ]
    documents = [
        {
            "name": "internship_report",
            "dataframe": pd.DataFrame(
                [
                    {
                        "page": 14,
                        "content": (
                            "CHAPTER 1 OVERVIEW OF THE COMPANY 1.1 HISTORY AND BACKGROUND "
                            "Brightpeers is a technology-driven software solutions company."
                        ),
                    }
                ]
            ),
            "schema_info": {"is_document": True},
        }
    ]

    assert gateway._should_prefer_structured_sources(
        "say something about the history and background about the company",
        structured,
        documents,
    ) is False


@pytest.mark.asyncio
async def test_document_rag_prompt_places_real_section_before_toc(monkeypatch):
    gateway = IntelligentQueryGateway()
    captured = {}

    df = pd.DataFrame(
        [
            {
                "page": 11,
                "content": (
                    "Table of Contents History and Background........................02 "
                    "Technology Stack Overview........................03"
                ),
            },
            {
                "page": 14,
                "content": (
                    "CHAPTER 1 OVERVIEW OF THE COMPANY 1.1 HISTORY AND BACKGROUND "
                    "Brightpeers is a technology-driven software solutions company "
                    "specializing in Artificial Intelligence, Machine Learning, and "
                    "Enterprise Software Development."
                ),
            },
        ]
    )

    fake_retrieval_module = types.ModuleType("app.services.retrieval_service")
    fake_retrieval_module.retrieval_service = types.SimpleNamespace(
        _execute_hybrid_semantic=AsyncMock(return_value=[])
    )
    monkeypatch.setitem(sys.modules, "app.services.retrieval_service", fake_retrieval_module)

    async def _fake_generate(prompt, **kwargs):
        captured["prompt"] = prompt
        return "Brightpeers is a technology-driven software solutions company."

    monkeypatch.setattr(llm_service, "generate", _fake_generate)

    result = await gateway._answer_from_document(
        "say something about the history and background about the company",
        {"name": "internship_report", "dataframe": df},
        time.time(),
    )

    assert result["result"]["response"].startswith("Brightpeers is")
    assert captured["prompt"].find("Brightpeers is") < captured["prompt"].find("Table of Contents")


@pytest.mark.asyncio
async def test_process_uses_structured_lookup_when_document_source_is_also_loaded(monkeypatch):
    gateway = IntelligentQueryGateway()

    customers_df = pd.DataFrame(
        [
            {"Name": "John", "Role": "Customer"},
            {"Name": "Jane", "Role": "Customer"},
        ]
    )
    report_df = pd.DataFrame(
        [
            {"page": 1, "content": "Find customer John Doe is an example query in this report."},
        ]
    )
    sources = [
        {"name": "customers", "dataframe": customers_df, "schema_info": {}},
        {"name": "internship_report", "dataframe": report_df, "schema_info": {"is_document": True}},
    ]

    def _fake_name_search(routed_sources, name, session_id=None):
        assert name == "John"
        return {
            "type": "single_record",
            "record": {"Name": "John", "Role": "Customer"},
            "response": "structured lookup",
            "confidence": 0.96,
        }

    fake_query_service_module = types.ModuleType("app.services.query_service")
    fake_query_service_module.query_service = types.SimpleNamespace(
        load_data_sources=AsyncMock(return_value=sources),
        _name_search=_fake_name_search,
    )
    fake_query_service_module.fmt_val = lambda value: value
    fake_query_service_module.clean_for_json = lambda value: value
    monkeypatch.setitem(sys.modules, "app.services.query_service", fake_query_service_module)

    async def _fail_document_route(*args, **kwargs):
        raise AssertionError("document RAG should not handle structured lookup queries")

    monkeypatch.setattr(gateway, "_answer_from_document", _fail_document_route)
    monkeypatch.setattr(llm_service, "generate", AsyncMock(return_value="not json"))

    seen = {}

    async def _fake_legacy(query, routed_sources, source_ids, session_id, t0):
        seen["source_names"] = [src["name"] for src in routed_sources]
        return {"type": "single_record", "response": "structured lookup", "confidence": 0.91}

    monkeypatch.setattr(gateway, "_legacy", _fake_legacy)

    result = await gateway.process("who is John?", source_ids=[1, 2], user_id="tester")

    assert result["result"]["type"] == "single_record"
    assert result["result"]["record"]["Name"] == "John"
    assert result["result"]["_engine"] == "structured_entity_lookup"
    assert seen == {}


@pytest.mark.asyncio
async def test_process_returns_no_llm_not_found_for_doc_only_entity_lookup(monkeypatch):
    gateway = IntelligentQueryGateway()
    sources = [
        {
            "name": "internship_report",
            "dataframe": pd.DataFrame(
                [{"page": 1, "content": "This report is about Brightpeers and the internship project."}]
            ),
            "schema_info": {"is_document": True},
        }
    ]

    fake_query_service_module = types.ModuleType("app.services.query_service")
    fake_query_service_module.query_service = types.SimpleNamespace(
        load_data_sources=AsyncMock(return_value=sources)
    )
    fake_query_service_module.fmt_val = lambda value: value
    fake_query_service_module.clean_for_json = lambda value: value
    monkeypatch.setitem(sys.modules, "app.services.query_service", fake_query_service_module)
    monkeypatch.setattr(llm_service, "generate", AsyncMock(side_effect=AssertionError("LLM should not run")))

    result = await gateway.process("who is John?", source_ids=[2], user_id="tester")

    assert result["result"]["type"] == "not_found"
    assert "John" in result["result"]["response"]
    assert result["result"]["_engine"] == "document_entity_lookup_not_found"


def test_finalize_syncs_pagination_state_for_legacy_retrieval():
    gateway = IntelligentQueryGateway()
    session_id = "gw-finalize-pagination-test"
    session_store.delete(session_id)

    result = {
        "type": "retrieval",
        "source_used": "customers",
        "raw_data": [
            {"CustomerID": "C001", "CustomerName": "John Doe", "Age": 29},
            {"CustomerID": "C002", "CustomerName": "Jane Roe", "Age": 34},
        ],
        "count": 5,
        "total_found": 20,
        "limit": 5,
        "offset": 0,
        "confidence": 0.91,
        "_engine": "legacy_data_forced",
    }

    wrapped = gateway._finalize(
        result,
        cache_key=None,
        t0=time.time() - 0.01,
        session_id=session_id,
        query="List 5 customers from the dataset.",
    )

    assert wrapped["result"]["type"] == "retrieval"

    pagination_state = get_pagination_state(session_id)
    assert pagination_state is not None
    assert pagination_state["base_query"] == "List 5 customers from the dataset."
    assert pagination_state["limit"] == 5
    assert pagination_state["offset"] == 0

    active_frame = get_active_query_frame(session_id)
    assert active_frame is not None
    assert active_frame["original_query"] == "List 5 customers from the dataset."
    assert active_frame["pagination"]["limit"] == 5
    assert active_frame["pagination"]["offset"] == 0

    session_store.delete(session_id)


def test_resume_pending_metric_clarification_rewrites_vague_institution_query():
    session_id = "gw-clarify-resume-test"
    session_store.delete(session_id)
    set_pending_clarification(
        session_id,
        {
            "base_query": "Which institution is the best?",
            "question": "What defines 'best' for you?",
            "options": [
                "Most ATM locations",
                "Widest geographic presence (cities)",
                "Most counties covered",
            ],
            "ambiguity_type": "metric",
        },
    )

    resumed_query, resumed = _resume_pending_clarification(
        session_id,
        "maximum number of locations",
    )

    assert resumed is True
    assert resumed_query == "Which institution has the highest number of ATM locations?"
    assert get_pending_clarification(session_id) is None

    session_store.delete(session_id)


@pytest.mark.asyncio
async def test_process_skips_fast_ambiguity_after_pending_clarification_resume(monkeypatch):
    gateway = IntelligentQueryGateway()
    session_id = "gw-clarify-process-test"
    session_store.delete(session_id)
    set_pending_clarification(
        session_id,
        {
            "base_query": "Which institution is the best?",
            "question": "What defines 'best' for you?",
            "options": [
                "Most ATM locations",
                "Widest geographic presence (cities)",
                "Most counties covered",
            ],
            "ambiguity_type": "metric",
        },
    )

    atm_df = pd.DataFrame(
        [
            {"InstitutionName": "ACMG Federal Credit Union", "City": "Austin", "County": "Travis"},
            {"InstitutionName": "ACMG Federal Credit Union", "City": "Dallas", "County": "Dallas"},
            {"InstitutionName": "Bank United", "City": "Austin", "County": "Travis"},
        ]
    )

    load_sources_mock = AsyncMock(
        return_value=[{"name": "atm_locations", "dataframe": atm_df}]
    )
    fake_query_service_module = types.ModuleType("app.services.query_service")
    fake_query_service_module.query_service = types.SimpleNamespace(
        load_data_sources=load_sources_mock
    )
    fake_query_service_module.fmt_val = lambda value: value
    fake_query_service_module.clean_for_json = lambda value: value
    monkeypatch.setitem(sys.modules, "app.services.query_service", fake_query_service_module)

    phase1_mock = AsyncMock(
        return_value=(
            '{"response_type":"impossible","understanding":"stub","query_pattern":"general",'
            '"explanation":"stub response for test"}'
        )
    )
    monkeypatch.setattr(llm_service, "generate", phase1_mock)

    calls = {"count": 0}

    def _fake_fast_ambiguity_check(query, sources):
        calls["count"] += 1
        return {
            "type": "clarification_needed",
            "ambiguity_type": "metric",
            "clarification_question": "What defines 'best' for you?",
            "suggested_options": ["Most ATM locations"],
            "original_query": query,
        }

    monkeypatch.setitem(
        sys.modules,
        "ambiguity_resolver",
        types.SimpleNamespace(fast_ambiguity_check=_fake_fast_ambiguity_check),
    )

    result = await gateway.process(
        "maximum number of locations",
        source_ids=[1],
        session_id=session_id,
        user_id="tester",
    )

    assert result["result"]["type"] != "clarification_needed"
    assert calls["count"] == 0
    assert load_sources_mock.await_count == 1
    assert phase1_mock.await_count >= 1

    session_store.delete(session_id)
