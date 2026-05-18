import json, logging
from typing import Any
import pandas as pd

logger = logging.getLogger(__name__)

try:
    from toon_format import encode as _toon_encode
    _TOON_AVAILABLE = True
except ImportError:
    _TOON_AVAILABLE = False

def to_llm(data: Any, fallback_indent: int = 2) -> str:
    if not _TOON_AVAILABLE:
        return json.dumps(data, default=str, indent=fallback_indent)
    try:
        return _toon_encode(data)
    except Exception as e:
        return json.dumps(data, default=str, indent=fallback_indent)

def df_to_llm(df: pd.DataFrame, max_rows: int = 50) -> str:
    return to_llm(df.head(max_rows).to_dict("records"))
