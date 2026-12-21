from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, func
from ..database.session import Base


class Click(Base):
    __tablename__ = "clicks"

    id = Column(Integer, primary_key=True, index=True)
    link_id = Column(Integer, ForeignKey("links.id"), nullable=False)
    at = Column(DateTime(timezone=True), server_default=func.now())
    referrer = Column(String, nullable=True)
    device = Column(String, nullable=True)
    ip_hash = Column(String, nullable=True)
