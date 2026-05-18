import pandas as pd

from app.services.grounded_query_router import try_grounded_query


def _make_sources():
    atm_df = pd.DataFrame(
        {
            "InstitutionName": [
                "ACMG Federal Credit Union",
                "ACMG Federal Credit Union",
                "ACMG Federal Credit Union",
                "Beacon Trust Bank",
                "Harbor State Bank",
            ],
            "City": ["Syracuse", "Syracuse", "Auburn", "Albany", "Syracuse"],
            "County": ["Onondaga", "Onondaga", "Cayuga", "Albany", "Onondaga"],
            "ZipCode": ["13209", "13209", "13021", "12207", None],
        }
    )
    customer_df = pd.DataFrame(
        {
            "CustomerName": ["John Doe", "Jane Roe", "Ernest Rivera"],
            "AccountBalance": [75, 62, 91],
            "Age": [29, 34, 41],
        }
    )
    return [
        {"name": "atm_locations", "dataframe": atm_df},
        {"name": "customers", "dataframe": customer_df},
    ]


def _make_sources_with_transactions():
    transaction_df = pd.DataFrame(
        {
            "TransactionID": ["TX1", "TX2", "TX3"],
            "AccountID": ["AC1", "AC2", "AC3"],
            "TransactionAmount": [877.81, 815.96, 795.31],
        }
    )
    return _make_sources() + [{"name": "bank_transactions_data_2", "dataframe": transaction_df}]


def test_group_count_rank_prefers_atm_source():
    result = try_grounded_query(
        "Which institution has the highest number of ATM locations?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "answer"
    assert "ACMG Federal Credit Union" in result["response"]
    assert result["source_used"] == "atm_locations"


def test_numeric_rank_returns_top_balance_customer():
    result = try_grounded_query(
        "Who are the top 2 customers by account balance?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "answer"
    assert result["source_used"] == "customers"
    assert result["raw_data"][0]["CustomerName"] == "Ernest Rivera"


def test_numeric_threshold_returns_filtered_customers():
    result = try_grounded_query(
        "Which customers have account balances greater than 70?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "customers"
    assert result["total_found"] == 2


def test_average_balance_uses_aggregate():
    result = try_grounded_query(
        "What is the average customer balance?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "analytics"
    assert result["source_used"] == "customers"
    assert "Average of AccountBalance" in result["response"]


def test_city_filter_returns_matching_location_rows():
    result = try_grounded_query(
        "List institutions located in Syracuse city.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "atm_locations"
    assert result["total_found"] == 3
    assert result["raw_data"][0]["InstitutionName"] == "ACMG Federal Credit Union"


def test_names_of_all_institutions_returns_distinct_list():
    result = try_grounded_query(
        "What are the names of all institutions?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert "ACMG Federal Credit Union" in result["data"]


def test_find_institutions_by_zip_returns_distinct_names():
    result = try_grounded_query(
        "Find institutions located in zip code 13209.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "atm_locations"
    assert result["total_found"] == 2
    assert all(row["ZipCode"] == "13209" for row in result["raw_data"])


def test_list_customers_prefers_customer_dataset_over_transactions():
    result = try_grounded_query(
        "List 5 customers from the dataset.",
        _make_sources_with_transactions(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "customers"
    assert result["data"] == ["Ernest Rivera", "Jane Roe", "John Doe"]


def test_average_balance_prefers_balance_dataset_over_transactions():
    result = try_grounded_query(
        "What is the average customer balance?",
        _make_sources_with_transactions(),
    )
    assert result is not None
    assert result["type"] == "analytics"
    assert result["source_used"] == "customers"
    assert "AccountBalance" in result["response"]


def test_missing_zip_filter_returns_rows():
    result = try_grounded_query(
        "Show ATM locations with missing zip codes.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "atm_locations"
    assert result["total_found"] == 1
