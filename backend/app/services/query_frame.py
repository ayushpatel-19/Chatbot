# """
# query_frame.py
# A typed QueryFrame dataclass that carries structured query state — entity, action, filters, sort order, pagination, etc. — through the pipeline. Replaces raw dicts between pipeline stages.
# """

# from dataclasses import asdict, dataclass, field
# from typing import Any, Dict, List, Optional


# @dataclass
# class QueryFrame:
#     original_query: str
#     target_entity: Optional[str] = None
#     action: str = ""
#     metric: Optional[str] = None
#     filters: List[Dict[str, Any]] = field(default_factory=list)
#     group_by: Optional[str] = None
#     answer_shape: Optional[str] = None
#     sort_order: Optional[str] = None
#     source_name: Optional[str] = None
#     source_names: List[str] = field(default_factory=list)
#     pending_slots: List[str] = field(default_factory=list)
#     pagination: Dict[str, int] = field(default_factory=dict)
#     projection_fields: List[str] = field(default_factory=list)
#     last_result_ids: List[str] = field(default_factory=list)

#     def to_dict(self) -> Dict[str, Any]:
#         return asdict(self)


# def build_query_frame(
#     *,
#     query: str,
#     target_entity: Optional[str] = None,
#     action: str = "",
#     metric: Optional[str] = None,
#     filters: Optional[List[Dict[str, Any]]] = None,
#     group_by: Optional[str] = None,
#     answer_shape: Optional[str] = None,
#     sort_order: Optional[str] = None,
#     source_name: Optional[str] = None,
#     source_names: Optional[List[str]] = None,
#     pending_slots: Optional[List[str]] = None,
#     limit: Optional[int] = None,
#     offset: Optional[int] = None,
#     projection_fields: Optional[List[str]] = None,
#     last_result_ids: Optional[List[str]] = None,
# ) -> Dict[str, Any]:
#     pagination: Dict[str, int] = {}
#     if limit is not None:
#         pagination["limit"] = int(limit)
#     if offset is not None:
#         pagination["offset"] = int(offset)

#     frame = QueryFrame(
#         original_query=query,
#         target_entity=target_entity,
#         action=action,
#         metric=metric,
#         filters=list(filters or []),
#         group_by=group_by,
#         answer_shape=answer_shape,
#         sort_order=sort_order,
#         source_name=source_name,
#         source_names=list(source_names or ([] if not source_name else [source_name])),
#         pending_slots=list(pending_slots or []),
#         pagination=pagination,
#         projection_fields=list(projection_fields or []),
#         last_result_ids=list(last_result_ids or []),
#     )
#     return frame.to_dict()
