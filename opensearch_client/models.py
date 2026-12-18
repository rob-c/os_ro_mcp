"""Pydantic v2 models for parsing OpenSearch REST responses safely."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _OpenSearchModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ResolvedIndexItem(_OpenSearchModel):
    name: str
    aliases: list[str] = Field(default_factory=list)


class ResolveIndexResponse(_OpenSearchModel):
    indices: list[ResolvedIndexItem] = Field(default_factory=list)


class DocsMetric(_OpenSearchModel):
    count: int = 0


class StoreMetric(_OpenSearchModel):
    size_in_bytes: int = 0


class ShardMetrics(_OpenSearchModel):
    docs: DocsMetric = Field(default_factory=DocsMetric)
    store: StoreMetric = Field(default_factory=StoreMetric)


class IndexStatsEntry(_OpenSearchModel):
    primaries: ShardMetrics = Field(default_factory=ShardMetrics)
    total: ShardMetrics = Field(default_factory=ShardMetrics)


class IndexStatsResponse(_OpenSearchModel):
    indices: dict[str, IndexStatsEntry] = Field(default_factory=dict)


class SumAgg(_OpenSearchModel):
    value: float = 0.0


class IndexBucket(_OpenSearchModel):
    key: str
    doc_count: int = 0
    field_sum: SumAgg = Field(default_factory=SumAgg)


class ByIndexAgg(_OpenSearchModel):
    buckets: list[IndexBucket] = Field(default_factory=list)


class IngestionAggs(_OpenSearchModel):
    by_index: ByIndexAgg = Field(default_factory=ByIndexAgg)


class IngestionSearchResponse(_OpenSearchModel):
    took: int | None = None
    aggregations: IngestionAggs = Field(default_factory=IngestionAggs)


class SavedObjectHit(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    id: str = Field(default="", alias="_id")
    index: str = Field(default="", alias="_index")
    source: dict[str, Any] = Field(default_factory=dict, alias="_source")


class HitsEnvelope(_OpenSearchModel):
    hits: list[SavedObjectHit] = Field(default_factory=list)


class SavedObjectsResponse(_OpenSearchModel):
    hits: HitsEnvelope = Field(default_factory=HitsEnvelope)
