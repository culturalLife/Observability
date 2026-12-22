"""
app/schemas/judges.py
---------------------
Request models for the Multi-Provider & Mistral Judges routes (app/api/v1/routes/judges.py).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ClassificationOption(BaseModel):
    value: str = Field(..., description="Label value, e.g. 'good', 'okay', 'poor'")
    description: str = Field(..., description="Criteria for this classification label")


class JudgeParams(BaseModel):
    """Sampling settings of a native Mistral judge (scorer config `params`)."""

    temperature: Optional[float] = Field(default=None, ge=0, le=1.5)
    top_p: Optional[float] = Field(default=None, gt=0, le=1)
    max_tokens: Optional[int] = Field(default=None, ge=0)
    random_seed: Optional[int] = Field(default=None, ge=0)


class CreateJudgeRequest(BaseModel):
    name: str = Field(..., description="Judge display name")
    description: str = Field(..., description="Purpose and objective of this judge")
    provider: Optional[str] = Field(default="mistral", description="LLM provider: mistral, openai, anthropic, nvidia, groq, google, custom")
    model_name: str = Field(default="mistral-large-latest", description="Model used for evaluation")
    output_type: str = Field(default="REGRESSION", description="REGRESSION or CLASSIFICATION")
    instructions: str = Field(..., description="Prompt instructions / rubric for evaluation")
    min_val: Optional[float] = Field(default=1.0, description="Minimum score for REGRESSION judge")
    max_val: Optional[float] = Field(default=5.0, description="Maximum score for REGRESSION judge")
    min_desc: Optional[str] = Field(default=None, description="Criteria for minimum score")
    max_desc: Optional[str] = Field(default=None, description="Criteria for maximum score")
    options: Optional[List[ClassificationOption]] = Field(default=None, description="Labels for CLASSIFICATION judge")
    tools: Optional[List[str]] = Field(default=None, description="Tools enabled for judge")
    api_key: Optional[str] = Field(default=None, description="API Key for external provider (persisted to server)")
    base_url: Optional[str] = Field(default=None, description="Custom base URL for external provider")
    params: Optional[JudgeParams] = Field(default=None, description="Sampling settings (native Mistral judges)")


class SaveCredentialsRequest(BaseModel):
    provider: str = Field(..., description="Target provider identifier (e.g. nvidia, openai, anthropic, groq, google)")
    api_key: Optional[str] = Field(default=None, description="API Key to save to backend")
    base_url: Optional[str] = Field(default=None, description="Custom base URL to save to backend")


class TestProviderCredentialsRequest(BaseModel):
    provider: str = Field(..., description="Target provider identifier (e.g. groq, nvidia, openai, anthropic, google, custom)")
    api_key: Optional[str] = Field(default=None, description="API Key to test")
    base_url: Optional[str] = Field(default=None, description="Base URL to test")


class EvalConversationRequest(BaseModel):
    messages: List[Dict[str, Any]] = Field(
        ...,
        description="Conversation history to evaluate, e.g. [{'role': 'user', 'content': '...'}, {'role': 'assistant', 'content': '...'}]",
    )
    properties: Optional[Dict[str, Any]] = Field(default=None, description="Optional extra metadata properties")
    api_key_override: Optional[str] = Field(default=None, description="Optional per-request API key override")
    base_url_override: Optional[str] = Field(default=None, description="Optional per-request Base URL override")
