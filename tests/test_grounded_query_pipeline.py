import os

import pandas as pd
import pytest

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests-only")
os.environ.setdefault("DEBUG", "True")

from app.services.grounded_query_pipeline import GroundedQueryPipeline
from app.services.session_store import get_active_query_frame, recall, session_store


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def generate(self, prompt, system_prompt=None, max_tokens=1024, timeout=30, ctx=4096, **kwargs):
        self.calls.append(
            {
                "prompt": prompt,
                "system_prompt": system_prompt,
                "max_tokens": max_tokens,
                "timeout": timeout,
                "ctx": ctx,
                "kwargs": kwargs,
            }
        )
        return self.responses.pop(0) if self.responses else None


def _make_customer_sources():
    customers = pd.DataFrame(
        {
            "CustomerID": [1, 2, 3],
            "CustomerName": ["John Doe", "Jane Roe", "Ernest Rivera"],
            "AccountBalance": [75, 62, 91],
        }
    )
    return [{"name": "customers", "dataframe": customers}]


def _make_customer_and_transaction_sources():
    customers = pd.DataFrame(
        {
            "CustomerID": [1, 2, 3],
            "CustomerName": ["John Doe", "Jane Roe", "Ernest Rivera"],
            "AccountBalance": [75, 62, 91],
        }
    )
    transactions = pd.DataFrame(
        {
            "TransactionID": ["TX1", "TX2", "TX3"],
            "AccountID": ["AC1", "AC2", "AC3"],
            "TransactionAmount": [877.81, 815.96, 795.31],
        }
    )
    return [
        {"name": "customers", "dataframe": customers},
        {"name": "bank_transactions_data_2", "dataframe": transactions},
    ]


def _make_client_sources():
    clients = pd.DataFrame(
        {
            "ClientID": [101, 102, 103, 104, 105],
            "ClientName": ["John Doe", "Jane Roe", "Ernest Rivera", "Asha Sen", "Lila Park"],
            "AccountBalance": [75, 62, 91, 88, 70],
        }
    )
    return [{"name": "banking_data", "dataframe": clients}]


def _make_large_client_sources():
    clients = pd.DataFrame(
        {
            "ClientID": [101, 102, 103, 104, 105, 106, 107, 108],
            "ClientName": [
                "John Doe",
                "Jane Roe",
                "Ernest Rivera",
                "Asha Sen",
                "Lila Park",
                "Mina Shah",
                "Leo Watts",
                "Amir Khan",
            ],
            "AccountBalance": [75, 62, 91, 88, 70, 64, 80, 73],
        }
    )
    return [{"name": "banking_data", "dataframe": clients}]


def _make_ambiguous_banking_sources():
    clients = pd.DataFrame(
        {
            "ClientID": ["PKR81288", "PKR95683"],
            "Name": ["Morgan Ellis", "Timothy Alexander"],
            "Age": [38, 46],
            "Credit Card Balance": [959.90, 120.0],
            "Bank Loans": [208909.68, 10000.0],
            "Bank Deposits": [41200.18, 5000.0],
            "Checking Accounts": [60588.50, 2200.0],
            "Saving Accounts": [24639.32, 1100.0],
        }
    )
    return [{"name": "banking_data", "dataframe": clients}]


def _make_atm_sources(include_employee: bool = False):
    atm_df = pd.DataFrame(
        {
            "InstitutionName": [
                "ACMG Federal Credit Union",
                "ACMG Federal Credit Union",
                "ACMG Federal Credit Union",
                "Beacon Trust Bank",
            ],
            "ATMAddress": ["1 Main St", "2 Main St", "3 Main St", "4 State St"],
            "City": ["Syracuse", "Syracuse", "Auburn", "Albany"],
            "County": ["Onondaga", "Onondaga", "Cayuga", "Albany"],
            "ZipCode": ["13209", "13209", "13021", "12207"],
        }
    )
    sources = [{"name": "atm_locations", "dataframe": atm_df}]
    if include_employee:
        employee_df = pd.DataFrame(
            {
                "EmployeeID": [1, 2],
                "State": ["IN", "NY"],
                "JobFunctionDescription": ["Top Hand", "Analyst"],
            }
        )
        sources.append({"name": "employee_data", "dataframe": employee_df})
    return sources


@pytest.mark.asyncio
async def test_lookup_query_who_is_john_returns_grounded_record():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process("Who is John Doe?", _make_customer_sources())

    assert result is not None
    assert result["type"] in {"single_record", "retrieval"}
    assert result["source_used"] == "customers"
    assert result["raw_data"][0]["CustomerName"] == "John Doe"


@pytest.mark.asyncio
async def test_pipeline_clarifies_vague_summary_query():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process("Show recent activity.", _make_customer_sources())

    assert result is not None
    assert result["type"] == "clarification_needed"
    assert "time range" in result["question"].lower() or "dataset" in result["question"].lower()


@pytest.mark.asyncio
async def test_pipeline_handles_customer_alias_when_dataset_uses_client_columns():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process("List 5 customers from the dataset.", _make_client_sources())

    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "banking_data"
    assert len(result["raw_data"]) == 5
    assert result["raw_data"][0]["ClientName"] == "John Doe"


@pytest.mark.asyncio
async def test_pipeline_continues_pagination_from_active_query_frame():
    pipeline = GroundedQueryPipeline()
    session_id = "grounded-pagination-test"
    session_store.delete(session_id)

    first = await pipeline.process(
        "List 5 customers from the dataset.",
        _make_large_client_sources(),
        session_id=session_id,
    )
    second = await pipeline.process(
        "list other 3",
        _make_large_client_sources(),
        session_id=session_id,
    )

    assert first is not None
    assert second is not None
    assert first["type"] == "retrieval"
    assert second["type"] == "retrieval"
    assert first["raw_data"][0]["ClientID"] == 101
    assert second["raw_data"][0]["ClientID"] == 106

    frame = get_active_query_frame(session_id)
    assert frame is not None
    assert frame["original_query"] == "List 5 customers from the dataset."
    assert frame["pagination"]["offset"] == 5


@pytest.mark.asyncio
async def test_pipeline_prefers_customer_balance_dataset_for_aggregate_queries():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "What is the average customer balance?",
        _make_customer_and_transaction_sources(),
    )

    assert result is not None
    assert result["type"] == "analytics"
    assert result["sources_used"] == ["customers"]
    assert "AccountBalance" in result["response"]


@pytest.mark.asyncio
async def test_pipeline_clarifies_ambiguous_balance_metric_without_exact_account_balance():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "What is the average customer balance?",
        _make_ambiguous_banking_sources(),
    )

    assert result is not None
    assert result["type"] == "clarification_needed"
    assert "balance-related measure" in result["question"].lower()


@pytest.mark.asyncio
async def test_pipeline_counts_balances_above_threshold_from_customer_dataset():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "How many customers have balances above 65?",
        _make_customer_and_transaction_sources(),
    )

    assert result is not None
    assert result["type"] == "count"
    assert result["count"] == 2
    assert result["sources_used"] == ["customers"]


@pytest.mark.asyncio
async def test_pipeline_profiles_balance_patterns_without_time_column():
    fake_llm = FakeLLM(
        [
            "Customer balances are right-skewed: the mean sits above the median, a few larger balances pull the average up, and there are no negative balances in this sample."
        ]
    )
    pipeline = GroundedQueryPipeline(llm_service=fake_llm)
    result = await pipeline.process(
        "What patterns do you observe in customer balances?",
        _make_customer_sources(),
    )

    assert result is not None
    assert result["type"] == "analysis"
    assert "skewed" in result["response"].lower()
    assert result["llm_budget"]["usage"][0]["purpose"] == "explain"


@pytest.mark.asyncio
async def test_pipeline_rejects_cross_dataset_query_without_shared_key():
    customers = pd.DataFrame(
        {
            "CustomerName": ["John Doe", "Jane Roe"],
            "AccountBalance": [75, 62],
        }
    )
    branches = pd.DataFrame(
        {
            "InstitutionName": ["ACMG Federal Credit Union", "Beacon Trust Bank"],
            "City": ["Syracuse", "Albany"],
        }
    )
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "Which customers made transactions near ACMG Federal Credit Union branches?",
        [
            {"name": "customers", "dataframe": customers},
            {"name": "branches", "dataframe": branches},
        ],
    )

    assert result is not None
    assert result["type"] == "not_supported"
    assert "approved join key" in result["response"].lower() or "cannot safely join" in result["response"].lower()


@pytest.mark.asyncio
async def test_pipeline_uses_llm_plan_for_supported_shared_key_join():
    transactions = pd.DataFrame(
        {
            "CustomerID": [1, 2, 1],
            "TransactionAmount": [120, 80, 55],
            "PaymentMode": ["UPI", "ATM", "UPI"],
        }
    )
    demographics = pd.DataFrame(
        {
            "CustomerID": [1, 2],
            "CustomerName": ["John Doe", "Jane Roe"],
            "AgeGroup": ["25-34", "35-44"],
        }
    )
    fake_llm = FakeLLM(
        [
            """
            {
              "mode": "execute",
              "understanding": "Join transactions with demographics on CustomerID and return UPI users.",
              "steps": [
                {
                  "id": "step1",
                  "op": "join",
                  "params": {
                    "left": "transactions",
                    "right": "demographics",
                    "how": "inner",
                    "on_left": "CustomerID",
                    "on_right": "CustomerID"
                  },
                  "output_as": "joined"
                },
                {
                  "id": "step2",
                  "op": "retrieve",
                  "params": {
                    "source": "joined",
                    "filters": [{"col": "PaymentMode", "op": "equals", "val": "UPI"}],
                    "limit": 10
                  },
                  "output_as": "result"
                }
              ]
            }
            """
        ]
    )
    pipeline = GroundedQueryPipeline(llm_service=fake_llm)
    result = await pipeline.process(
        "Show demographic details of users who did UPI transactions.",
        [
            {"name": "transactions", "dataframe": transactions},
            {"name": "demographics", "dataframe": demographics},
        ],
    )

    assert result is not None
    assert result["type"] == "retrieval"
    assert result["sources_used"] == ["transactions", "demographics"]
    assert len(result["raw_data"]) == 2
    assert result["raw_data"][0]["CustomerName"] == "John Doe"
    assert len(fake_llm.calls) <= 1


@pytest.mark.asyncio
async def test_pipeline_clarifies_single_institution_atm_query():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "Show all ATM locations for a single institution.",
        _make_atm_sources(),
    )

    assert result is not None
    assert result["type"] == "clarification_needed"
    assert "institution" in result["question"].lower()


@pytest.mark.asyncio
async def test_pipeline_resumes_institution_clarification_with_same_session():
    pipeline = GroundedQueryPipeline()
    session_id = "grounded-institution-clarify-test"
    session_store.delete(session_id)

    first = await pipeline.process(
        "Show all ATM locations for a single institution.",
        _make_atm_sources(),
        session_id=session_id,
    )
    second = await pipeline.process(
        "ACMG Federal Credit Union",
        _make_atm_sources(),
        session_id=session_id,
    )

    assert first is not None
    assert first["type"] == "clarification_needed"
    assert second is not None
    assert second["type"] == "retrieval"
    assert second["source_used"] == "atm_locations"
    assert second["total_found"] == 3


@pytest.mark.asyncio
async def test_pipeline_lists_institutions_by_zip_without_drifting_to_unrelated_sources():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "Find institutions located in zip code 13209.",
        _make_atm_sources(include_employee=True),
    )

    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert result["data"] == ["ACMG Federal Credit Union"]


@pytest.mark.asyncio
async def test_pipeline_returns_atm_locations_in_county_with_unrelated_sources_present():
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "Show all ATM locations in Onondaga county.",
        _make_atm_sources(include_employee=True),
    )

    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "atm_locations"
    assert result["total_found"] == 2


@pytest.mark.asyncio
async def test_pipeline_resolves_detail_lookup_by_id_without_llm():
    clients = pd.DataFrame(
        {
            "ClientID": ["PKR81288", "PKR95683"],
            "Name": ["Morgan Ellis", "Timothy Alexander"],
            "Age": [38, 46],
        }
    )
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "PKR81288 details",
        [{"name": "banking_data", "dataframe": clients}],
    )

    assert result is not None
    assert result["type"] == "single_record"
    assert result["record"]["ClientID"] == "PKR81288"


@pytest.mark.asyncio
async def test_pipeline_remembers_grounded_single_record_for_followups():
    clients = pd.DataFrame(
        {
            "ClientID": ["PKR95683"],
            "Name": ["Timothy Alexander"],
            "Age": [46],
        }
    )
    pipeline = GroundedQueryPipeline()
    session_id = "grounded-followup-test"
    session_store.delete(session_id)

    result = await pipeline.process(
        "who is Timothy Alexander",
        [{"name": "banking_data", "dataframe": clients}],
        session_id=session_id,
    )

    assert result is not None
    ctx = recall(session_id)
    assert ctx is not None
    assert ctx["record"]["Name"] == "Timothy Alexander"


@pytest.mark.asyncio
async def test_pipeline_handles_date_range_sum_with_filters():
    transactions = pd.DataFrame(
        {
            "TransactionDate": pd.to_datetime(
                ["2023-08-24", "2023-08-24", "2023-08-25", "2023-08-26"]
            ),
            "TransactionType": ["Credit", "Debit", "Credit", "Credit"],
            "TransactionAmount": [1500.0, 999.0, 2100.0, 5000.0],
        }
    )
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "want the total transaction for the date range from 24/08/2023 to 25/08/2023 and type credit where credit amount must be greater than 1000.",
        [{"name": "bank_transactions_data_2", "dataframe": transactions}],
    )

    assert result is not None
    assert result["type"] == "analytics"
    assert result["sources_used"] == ["bank_transactions_data_2"]
    assert "3,600" in result["response"] or "3600" in result["response"]


@pytest.mark.asyncio
async def test_pipeline_handles_date_range_sum_with_filters_when_reference_sources_are_loaded():
    transactions = pd.DataFrame(
        {
            "TransactionDate": pd.to_datetime(
                ["2023-08-24", "2023-08-24", "2023-08-25", "2023-08-26"]
            ),
            "TransactionType": ["Credit", "Debit", "Credit", "Credit"],
            "TransactionAmount": [1500.0, 999.0, 2100.0, 5000.0],
        }
    )
    pipeline = GroundedQueryPipeline()
    result = await pipeline.process(
        "want the total transaction for the date range from 24/08/2023 to 25/08/2023 and type credit where credit amount must be greater than 1000.",
        _make_atm_sources() + [{"name": "bank_transactions_data_2", "dataframe": transactions}],
    )

    assert result is not None
    assert result["type"] == "analytics"
    assert result["sources_used"] == ["bank_transactions_data_2"]
    assert "3,600" in result["response"] or "3600" in result["response"]


@pytest.mark.asyncio
async def test_pipeline_generates_grounded_explanation_for_anomaly_query():
    transactions = pd.DataFrame(
        {
            "TransactionID": [1, 2, 3, 4, 5],
            "TransactionAmount": [20, 25, 22, 24, 400],
            "TransactionDate": pd.to_datetime(
                ["2025-01-01", "2025-01-03", "2025-01-07", "2025-01-10", "2025-01-15"]
            ),
        }
    )
    fake_llm = FakeLLM(
        [
            "Transaction 5 stands out because its amount is far above the normal range in the dataset."
        ]
    )
    pipeline = GroundedQueryPipeline(llm_service=fake_llm)
    result = await pipeline.process(
        "Which transaction looks unusual and why?",
        [{"name": "transactions", "dataframe": transactions}],
    )

    assert result is not None
    assert result["type"] == "analysis"
    assert "stands out" in result["response"]
    assert result["llm_budget"]["usage"][0]["purpose"] == "explain"
