from sqlalchemy import Column, Integer, String, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from ..database.session import Base


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key = Column(String, primary_key=True)
    user_id = Column(Integer, primary_key=True)
    endpoint = Column(String, primary_key=True)
    response_body = Column(JSONB, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
