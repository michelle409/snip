from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from ..database.session import Base


class EventLog(Base):
    __tablename__ = "event_log"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String, nullable=False, unique=True)
    event_type = Column(String, nullable=False)
    actor_id = Column(Integer, nullable=True)
    workspace_id = Column(Integer, nullable=True)
    payload = Column(JSONB, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
