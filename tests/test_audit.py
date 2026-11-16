import pytest
from datetime import datetime
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from src.models.audit import Base, AuditLog

@pytest.fixture
def session():
    """Create a fresh in-memory SQLite database for testing."""
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()

def test_audit_log_creation(session):
    """Test that an audit log can be created and retrieved, ensuring strict separation of claims and observations."""
    log = AuditLog(
        artifact_id="art-123",
        agent_id="agent-456",
        event_type="creation",
        parent_artifact_id="art-000",
        agent_claims={"files_written": ["main.py"]},
        system_observations={"files_observed": ["main.py"], "tests_passed": True}
    )
    session.add(log)
    session.commit()
    
    saved_log = session.query(AuditLog).filter_by(artifact_id="art-123").first()
    assert saved_log is not None
    assert saved_log.agent_id == "agent-456"
    assert saved_log.event_type == "creation"
    assert saved_log.parent_artifact_id == "art-000"
    
    # Verify STD-AUD-1 compliance
    assert saved_log.agent_claims == {"files_written": ["main.py"]}
    assert saved_log.system_observations == {"files_observed": ["main.py"], "tests_passed": True}
    
    assert saved_log.id is not None
    assert isinstance(saved_log.id, str)
    assert saved_log.timestamp is not None
    assert saved_log.timestamp.tzinfo is not None

def test_audit_log_defaults(session):
    """Test that default values are correctly applied for missing optional fields."""
    log = AuditLog(
        artifact_id="art-789",
        agent_id="agent-101",
        event_type="validation"
    )
    session.add(log)
    session.commit()
    
    saved_log = session.query(AuditLog).filter_by(artifact_id="art-789").first()
    
    # Verify defaults for JSON fields are empty dicts
    assert saved_log.agent_claims == {}
    assert saved_log.system_observations == {}
    
    # Verify provenance defaults
    assert saved_log.parent_artifact_id is None
    assert isinstance(saved_log.timestamp, datetime)
