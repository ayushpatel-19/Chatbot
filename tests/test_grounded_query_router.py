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


def _make_sources_with_sparse_balance_rows():
    atm_df = pd.DataFrame(
        {
            "InstitutionName": ["ACMG Federal Credit Union"],
            "City": ["Syracuse"],
            "County": ["Onondaga"],
            "ZipCode": ["13209"],
        }
    )
    customer_df = pd.DataFrame(
        {
            "CustomerName": [None, "Jane Roe", "Ernest Rivera"],
            "AccountBalance": [999999.0, 62, 91],
            "Age": [None, 34, 41],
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


def _make_city_only_atm_source():
    atm_df = pd.DataFrame(
        {
            "InstitutionName": [
                "ACMG Federal Credit Union",
                "Beacon Trust Bank",
            ],
            "City": ["Syracuse", "Albany"],
            "ZipCode": ["13209", "12207"],
        }
    )
    return [{"name": "atm_locations", "dataframe": atm_df}]


def _make_sources_with_banking_master_data():
    banking_df = pd.DataFrame(
        {
            "ClientID": ["PKR1", "PKR2", "PKR3"],
            "Name": ["Timothy Alexander", "Jane Roe", "Ernest Rivera"],
            "Age": [46, 34, 41],
            "Joined Bank": pd.to_datetime(["2002-06-02", "2011-01-01", "2014-02-02"]),
            "Credit Card Balance": [959.90, 62.0, 91.0],
            "Bank Loans": [208909.68, 14000.0, 5000.0],
            "Bank Deposits": [41200.18, 1000.0, 2000.0],
            "Checking Accounts": [60588.50, 1200.0, 2200.0],
            "Saving Accounts": [24639.32, 900.0, 1100.0],
        }
    )
    return _make_sources() + [{"name": "banking_data", "dataframe": banking_df}]


def _make_ambiguous_balance_only_source():
    banking_df = pd.DataFrame(
        {
            "ClientID": ["PKR1", "PKR2", "PKR3"],
            "Name": ["Timothy Alexander", "Jane Roe", "Ernest Rivera"],
            "Age": [46, 34, 41],
            "Joined Bank": pd.to_datetime(["2002-06-02", "2011-01-01", "2014-02-02"]),
            "Credit Card Balance": [959.90, 62.0, 91.0],
            "Bank Loans": [208909.68, 14000.0, 5000.0],
            "Bank Deposits": [41200.18, 1000.0, 2000.0],
            "Checking Accounts": [60588.50, 1200.0, 2200.0],
            "Saving Accounts": [24639.32, 900.0, 1100.0],
        }
    )
    return [{"name": "banking_data", "dataframe": banking_df}]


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


def test_city_filter_returns_matching_institutions():
    result = try_grounded_query(
        "List institutions located in Syracuse city.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert "ACMG Federal Credit Union" in result["data"]
    assert "Harbor State Bank" in result["data"]


def test_names_of_all_institutions_returns_distinct_list():
    result = try_grounded_query(
        "What are the names of all institutions?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert "ACMG Federal Credit Union" in result["data"]


def test_names_of_all_institutions_ignores_banking_measure_columns():
    result = try_grounded_query(
        "What are the names of all institutions?",
        _make_sources_with_banking_master_data(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert result["data"] == [
        "ACMG Federal Credit Union",
        "Beacon Trust Bank",
        "Harbor State Bank",
    ]


def test_find_institutions_by_zip_returns_distinct_names():
    result = try_grounded_query(
        "Find institutions located in zip code 13209.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "list"
    assert result["source_used"] == "atm_locations"
    assert result["data"] == ["ACMG Federal Credit Union"]


def test_list_customers_prefers_customer_dataset_over_transactions():
    result = try_grounded_query(
        "List 5 customers from the dataset.",
        _make_sources_with_transactions(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "customers"
    assert [row["CustomerName"] for row in result["raw_data"]] == ["John Doe", "Jane Roe", "Ernest Rivera"]


def test_average_balance_prefers_balance_dataset_over_transactions():
    result = try_grounded_query(
        "What is the average customer balance?",
        _make_sources_with_transactions(),
    )
    assert result is not None
    assert result["type"] == "analytics"
    assert result["source_used"] == "customers"
    assert "AccountBalance" in result["response"]


def test_ambiguous_balance_question_abstains_when_only_qualified_balance_measures_exist():
    result = try_grounded_query(
        "What is the average customer balance?",
        _make_ambiguous_balance_only_source(),
    )
    assert result is None


def test_missing_zip_filter_returns_rows():
    result = try_grounded_query(
        "Show ATM locations with missing zip codes.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "retrieval"
    assert result["source_used"] == "atm_locations"
    assert result["total_found"] == 1


def test_numeric_rank_excludes_null_customer_rows_for_customer_questions():
    result = try_grounded_query(
        "Who are the top 2 customers by account balance?",
        _make_sources_with_sparse_balance_rows(),
    )
    assert result is not None
    assert result["type"] == "answer"
    assert result["source_used"] == "customers"
    assert result["raw_data"][0]["CustomerName"] == "Ernest Rivera"


def test_plural_group_rank_returns_multiple_counties():
    result = try_grounded_query(
        "Which counties have the most ATM locations?",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "answer"
    assert len(result["raw_data"]) >= 2
    assert result["raw_data"][0]["County"] == "Onondaga"


def test_county_query_abstains_when_only_city_level_geo_exists():
    result = try_grounded_query(
        "Which counties have the most ATM locations?",
        _make_city_only_atm_source(),
    )
    assert result is None


def test_group_rank_can_include_related_city_details():
    result = try_grounded_query(
        "Find the top 2 institutions by ATM count and list their cities.",
        _make_sources(),
    )
    assert result is not None
    assert result["type"] == "answer"
    assert result["raw_data"][0]["InstitutionName"] == "ACMG Federal Credit Union"
    assert "City" in result["raw_data"][0]
    assert "Syracuse" in result["formatted_answer"]
