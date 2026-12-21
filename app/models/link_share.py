from sqlalchemy import Column, Integer, DateTime, ForeignKey, func
from ..database.session import Base


class LinkShare(Base):
    __tablename__ = "link_shares"

    id = Column(Integer, primary_key=True, index=True)
    link_id = Column(Integer, ForeignKey("links.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    shared_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
