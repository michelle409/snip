from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, func
from ..database.session import Base


class Workspace(Base):
    """A grouping INSIDE a tenant — e.g. 'Diwali Campaign 2026', 'Newsletter'.
    This is what the PDF calls a workspace. A tenant can have many of these."""
    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True, index=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"), nullable=False)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
