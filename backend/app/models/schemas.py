# schemas.py
from pydantic import BaseModel
from typing import Optional, Dict, Any, List
from datetime import datetime

class DataSourceCreate(BaseModel):
    name: str
    source_type: str
    file_path: Optional[str] = None
    connection_string: Optional[str] = None

class DataSourceResponse(BaseModel):
    id: int
    name: str
    source_type: str
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True

class QueryRequest(BaseModel):
    query: str
    source_ids: Optional[List[int]] = None

class QueryResponse(BaseModel):
    query: str
    result: Any
    confidence_score: float
    execution_time: float
    sources_used: List[str]

class AlertResponse(BaseModel):
    id: int
    title: str
    description: str
    severity: str
    alert_type: str
    created_at: datetime
    is_acknowledged: bool

    class Config:
        from_attributes = True

class AnalyticsRequest(BaseModel):
    metric_name: str
    source_id: Optional[int] = None
    time_range: Optional[str] = None

class AnalyticsResponse(BaseModel):
    metric_name: str
    value: Any
    metadata: Dict[str, Any]
    calculated_at: datetime
