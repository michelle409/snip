from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Float
from sqlalchemy.sql import func
from ..database.session import Base


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    date_range = Column(String, nullable=False)         # e.g. "2026-12-01,2026-12-18"
    format = Column(String, nullable=False, default="pdf")  # pdf or csv
    status = Column(String, nullable=False, default="queued")  # queued / running / ready / failed
    progress = Column(Float, nullable=True)              # 0.0 to 1.0
    file_url = Column(String, nullable=True)             # path to generated file
    error = Column(String, nullable=True)                # error message if failed
    expires_at = Column(DateTime, nullable=True)         # download link expires after 7 days
    event_id = Column(String, nullable=True)             # for idempotency
    attempt = Column(Integer, nullable=True, default=1)  # retry attempt count
    created_at = Column(DateTime, server_default=func.now())
