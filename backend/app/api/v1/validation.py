"""
FastAPI Router for Artifact AST Validation and Verification Gate.

Provides endpoints to validate code syntax before queueing orchestration workflows,
fulfilling the orchestration layer integration requirements.
"""

from typing import Any, Dict
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from src.schemas.validation import ValidationInput, ValidationOutput
from src.validation.ast_validator import PythonASTValidator, ASTObservation
from src.nodes.ast_validation_node import validate_python_ast_node

router = APIRouter(prefix="/validation", tags=["validation"])


class ASTValidationRequest(BaseModel):
    """Claim provided by agent or caller."""
    artifact_id: str = Field(..., description="Unique artifact identifier")
    code_content: str = Field(..., description="Python source code to parse")
    language: str = Field(default="python", description="Programming language")


class ASTValidationResponse(BaseModel):
    """
    Dual payload separating agent claim from compiler observation (STD-AUD-1).
    """
    claim: Dict[str, Any] = Field(..., description="Claim submitted by client")
    observation: ASTObservation = Field(..., description="Observation recorded by AST validator")
    is_valid: bool = Field(..., description="Flag determining if artifact meets syntax standard")
    validation_output: ValidationOutput = Field(..., description="LangGraph compatible validation output")


@router.post(
    "/ast",
    response_model=ASTValidationResponse,
    status_code=status.HTTP_200_OK,
    summary="Validate Python artifact via AST parser",
    description="Parses Python code to catch syntax, indentation, and structure errors before execution.",
)
async def validate_python_code_ast(request: ASTValidationRequest) -> ASTValidationResponse:
    """FastAPI endpoint validating Python code via the AST engine."""
    input_payload = ValidationInput(
        artifact_id=request.artifact_id,
        code_content=request.code_content,
        language=request.language,
    )

    graph_state = {"validation_input": input_payload.model_dump()}
    result_state = validate_python_ast_node(graph_state)

    obs_data = result_state.get("ast_observation", {})
    obs = ASTObservation(**obs_data)
    val_out_data = result_state.get("validation_output", {})
    val_out = ValidationOutput(**val_out_data)

    return ASTValidationResponse(
        claim={
            "artifact_id": request.artifact_id,
            "language": request.language,
            "code_length": len(request.code_content),
        },
        observation=obs,
        is_valid=obs.is_valid,
        validation_output=val_out,
    )
