from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, func
from ..database.session import Base


class Link(Base):
    __tablename__ = "links"

    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    code = Column(String, nullable=False, unique=True, index=True)
    destination_url = Column(String, nullable=False)
    title = Column(String, nullable=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    deleted_at = Column(DateTime(timezone=True), nullable=True)
