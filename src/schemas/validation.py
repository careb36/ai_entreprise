from pydantic import BaseModel, Field
from typing import List, Dict, Any

class ValidationInput(BaseModel):
    """Schema for the input to the validation node. Represents claims made by the AI agent."""
    artifact_id: str = Field(..., description="ID of the artifact being validated")
    code_content: str = Field(..., description="The AI-generated code to evaluate")
    language: str = Field(default="python", description="Programming language of the code")
    timeout_seconds: int = Field(default=10, description="Timeout for the sandbox execution")
    dependencies: List[str] = Field(default_factory=list, description="List of required dependencies")

class ValidationOutput(BaseModel):
    """Schema for the output from the validation node. Represents observations made by the sandbox."""
    artifact_id: str = Field(..., description="ID of the artifact being validated")
    is_valid: bool = Field(..., description="Whether the code passed validation (observation)")
    execution_logs: str = Field(..., description="Standard output and standard error from the execution (observation)")
    errors: List[str] = Field(default_factory=list, description="List of specific errors encountered (observation)")
    security_flags: List[str] = Field(default_factory=list, description="List of security issues found (observation)")
    metrics: Dict[str, Any] = Field(default_factory=dict, description="Execution metrics like time and memory (observation)")
