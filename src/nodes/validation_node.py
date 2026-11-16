import os
import logging
from typing import Dict, Any, Optional
from src.schemas.validation import ValidationInput, ValidationOutput

logger = logging.getLogger(__name__)

# Configured by environment (STD-OPS-1)
DEFAULT_TIMEOUT = int(os.getenv("SANDBOX_DEFAULT_TIMEOUT_SECONDS", "10"))

class SandboxExecutor:
    """
    Interface for sandbox execution (STD-ARCH-2).
    In production, this should be implemented by a concrete sandbox (e.g., Docker, gVisor).
    """
    def execute(self, code: str, language: str, timeout: int) -> Dict[str, Any]:
        # Default mock implementation for architectural definition
        return {
            "success": True,
            "stdout": "Execution successful (mock)",
            "stderr": "",
            "security_flags": []
        }

def validate_artifact_node(state: Dict[str, Any], executor: Optional[SandboxExecutor] = None) -> Dict[str, Any]:
    """
    LangGraph node to securely evaluate and validate AI-generated code.
    
    Expects state to contain a 'validation_input' key matching ValidationInput schema.
    Updates state with a 'validation_output' key matching ValidationOutput schema.
    """
    if executor is None:
        executor = SandboxExecutor()
        
    logger.info("Starting artifact validation node")
    
    try:
        # Extract input
        input_data = state.get("validation_input", {})
        if "timeout_seconds" not in input_data:
            input_data["timeout_seconds"] = DEFAULT_TIMEOUT
            
        validation_input = ValidationInput(**input_data)
        
        # Execute in sandbox
        logger.info("Executing artifact %s in sandbox", validation_input.artifact_id)
        result = executor.execute(
            code=validation_input.code_content,
            language=validation_input.language,
            timeout=validation_input.timeout_seconds
        )
        
        # Evaluate results
        is_valid = result.get("success", False) and not result.get("security_flags")
        errors = []
        if result.get("stderr"):
            errors.append(result["stderr"])
        if not result.get("success"):
            errors.append("Execution failed or timed out")
            
        # Format logs
        stdout = result.get("stdout", "")
        stderr = result.get("stderr", "")
        logs = stdout
        if stderr:
            logs = f"{stdout}\n{stderr}" if stdout else stderr
            
        output = ValidationOutput(
            artifact_id=validation_input.artifact_id,
            is_valid=is_valid,
            execution_logs=logs,
            errors=errors,
            security_flags=result.get("security_flags", [])
        )
        
        # Update state
        return {"validation_output": output.model_dump()}
        
    except Exception as e:
        logger.error("Error during validation: %s", str(e))
        # Return a failed validation output
        output = ValidationOutput(
            artifact_id=state.get("validation_input", {}).get("artifact_id", "unknown"),
            is_valid=False,
            execution_logs="",
            errors=[f"Internal validation error: {str(e)}"],
            security_flags=[]
        )
        return {"validation_output": output.model_dump()}
