from sqlalchemy import Column, Integer, String, DateTime, Boolean, ForeignKey, Text
from sqlalchemy.sql import func
from ..database.session import Base


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    type = Column(String, nullable=False)
    title = Column(String, nullable=False)
    body = Column(Text, nullable=True)
    link = Column(String, nullable=True)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())


class NotificationPref(Base):
    __tablename__ = "notification_prefs"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    event_type = Column(String, primary_key=True)
    in_app = Column(Boolean, default=True, nullable=False)
    email = Column(Boolean, default=True, nullable=False)


class EmailLog(Base):
    __tablename__ = "email_log"

    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String, nullable=False)
    to = Column(String, nullable=False)
    template = Column(String, nullable=False)
    priority = Column(Integer, default=1)
    attempt = Column(Integer, default=1)
    last_response = Column(Text, nullable=True)
    next_try_at = Column(DateTime, nullable=True)
    status = Column(String, default="queued")
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
