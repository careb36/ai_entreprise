import logging
import os
from typing import Dict, Any, Protocol

from src.backend.schemas.validation import AgentClaim, ExecutionObservation, ValidationStateUpdate

logger = logging.getLogger(__name__)

class SandboxClient(Protocol):
    """Explicit interface for the sandbox execution service (STD-ARCH-2)."""
    def execute(self, code: str, language: str, dependencies: list[str], timeout_seconds: int) -> dict[str, Any]:
        ...

class AuditClient(Protocol):
    """Explicit interface for the PostgreSQL audit layer (STD-ARCH-2)."""
    def record_validation(self, artifact_id: str, claim: dict[str, Any], observation: dict[str, Any], is_valid: bool) -> None:
        ...

class SandboxExecutionError(Exception):
    """Raised when the sandbox service fails to execute the artifact."""
    pass

class ValidationNode:
    """
    LangGraph node responsible for validating AI-generated artifacts.
    Adheres to STD-ARCH-2: Single responsibility (validation) and explicit interfaces.
    """
    def __init__(self, sandbox_client: SandboxClient, audit_client: AuditClient):
        self.sandbox_client = sandbox_client
        self.audit_client = audit_client

    def __call__(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes the validation logic.
        
        Args:
            state: The current LangGraph state dictionary.
            
        Returns:
            A dictionary with the updated state fields.
        """
        try:
            claim_data = state.get("claim")
            if not claim_data:
                raise ValueError("State missing 'claim' data.")
                
            claim = AgentClaim(**claim_data)
            
            # Structured logging without secrets (STD-OPS-1)
            logger.info(
                "Validating AI artifact in sandbox",
                extra={"artifact_id": claim.artifact_id, "language": claim.language}
            )
            
            # Timeout configured by environment with safe fallback (STD-OPS-1)
            timeout = int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "30"))
            
            # Execute in sandbox to generate the observation
            observation_data = self.sandbox_client.execute(
                code=claim.code,
                language=claim.language,
                dependencies=claim.dependencies,
                timeout_seconds=timeout
            )
            
            observation = ExecutionObservation(**observation_data)
            
            # Evaluate validity: successful exit code and no security violations
            is_valid = (
                observation.exit_code == 0 and 
                len(observation.security_violations) == 0
            )
            
            # Persist to PostgreSQL relational audit layer
            self.audit_client.record_validation(
                artifact_id=claim.artifact_id,
                claim=claim.model_dump(),
                observation=observation.model_dump(),
                is_valid=is_valid
            )
            
            update = ValidationStateUpdate(
                observation=observation,
                is_valid=is_valid
            )
            
            return update.model_dump()
            
        except Exception as e:
            logger.error("Validation node failed", exc_info=True, extra={"error": str(e)})
            # Fail loudly rather than silently (STD-OPS-1)
            raise SandboxExecutionError(f"Failed to validate artifact: {str(e)}") from e
