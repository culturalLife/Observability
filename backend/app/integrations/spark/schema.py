"""
app/integrations/spark/schema.py
----------------------------------
Explicit PySpark StructType schemas for Mistral API payloads.

Explicit schemas are required for production PySpark:
  - Avoids schema-inference scan (2× read overhead)
  - Guarantees column names/types across API response shape changes
  - Prevents AnalysisException on missing nullable fields
"""

from __future__ import annotations

from pyspark.sql.types import (
    ArrayType,
    DoubleType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

MISTRAL_TRACE_SCHEMA = StructType([
    StructField("trace_id",                         StringType(),          True),
    StructField("root_span_id",                     StringType(),          True),
    StructField("root_span_name",                   StringType(),          True),
    StructField("customer_id",                      StringType(),          True),
    StructField("organization_id",                  StringType(),          True),
    StructField("workspace_id",                     StringType(),          True),
    StructField("user_id",                          StringType(),          True),
    StructField("service_name",                     StringType(),          True),
    StructField("environment",                      StringType(),          True),
    StructField("conversation_id",                  StringType(),          True),
    StructField("workflow_name",                    StringType(),          True),
    StructField("agent_id",                         StringType(),          True),
    StructField("agent_name",                       StringType(),          True),
    StructField("status_code",                      StringType(),          True),
    StructField("error_count",                      LongType(),            True),
    StructField("span_count",                       LongType(),            True),
    StructField("gen_ai_span_count",                LongType(),            True),
    StructField("llm_call_count",                   LongType(),            True),
    StructField("tool_call_count",                  LongType(),            True),
    StructField("retrieval_count",                  LongType(),            True),
    StructField("evaluation_count",                 LongType(),            True),
    StructField("input_tokens",                     LongType(),            True),
    StructField("output_tokens",                    LongType(),            True),
    StructField("cache_read_input_tokens",          LongType(),            True),
    StructField("cache_creation_input_tokens",      LongType(),            True),
    StructField("start_time",                       TimestampType(),       True),
    StructField("end_time",                         TimestampType(),       True),
    StructField("duration_ns",                      LongType(),            True),
    StructField("duration_sec",                     DoubleType(),          True),
    StructField("models_used",                      ArrayType(StringType()), True),
    StructField("tools_used",                       ArrayType(StringType()), True),
    StructField("first_turn_last_input_message",    StringType(),          True),
    StructField("first_turn_last_output_message",   StringType(),          True),
    StructField("last_turn_last_input_message",     StringType(),          True),
    StructField("last_turn_last_output_message",    StringType(),          True),
])
