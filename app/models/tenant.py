from sqlalchemy import Column, Integer, String, DateTime, func
from ..database.session import Base


class Tenant(Base):
    """The company-level boundary — one row per /signup. Was called 'Workspace' before;
    renamed because a real workspace (Diwali Campaign, Newsletter, etc.) is a sub-group
    INSIDE a company, not the company itself."""
    __tablename__ = "tenants"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    email_domain = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
