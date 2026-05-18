# In any new file, e.g., my_new_capability.py:
from app.services.capability_registry import capability_registry

@capability_registry.register("my_operation")
def handle_my_operation(df, params, context):
    # df: pandas DataFrame
    # params: dict from LLM plan
    # context: {"llm_service": ..., "sources": [...]}

    result_value = df[params["column"]].my_custom_logic()

    return {
        "type": "my_result",
        "value": result_value,
        "formatted_answer": f"Result: {result_value}",
        "confidence": 0.90,
    }
