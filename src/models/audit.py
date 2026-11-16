from datetime import datetime, timezone
import uuid
from sqlalchemy import Column, String, DateTime, JSON
from sqlalchemy.orm import declarative_base

Base = declarative_base()

class AuditLog(Base):
    """
    AuditLog tracks the provenance and lifecycle of AI-generated artifacts.
    Adheres to STD-AUD-1 by strictly separating agent claims from system observations.
    """
    __tablename__ = 'audit_logs'

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    artifact_id = Column(String, nullable=False, index=True)
    agent_id = Column(String, nullable=False)
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    
    # Provenance data
    event_type = Column(String, nullable=False, index=True) # e.g., 'creation', 'validation', 'execution'
    parent_artifact_id = Column(String, nullable=True, index=True)
    
    # STD-AUD-1: Claims and observations never share a field
    agent_claims = Column(JSON, nullable=False, default=dict)
    system_observations = Column(JSON, nullable=False, default=dict)
