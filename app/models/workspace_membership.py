from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, func
from ..database.session import Base


class WorkspaceMembership(Base):
    """Who is in a workspace, and their ROLE WITHIN IT — separate from their company role.
    A company Coordinator might only be a 'member' of one workspace and not in another at all."""
    __tablename__ = "workspace_memberships"

    id = Column(Integer, primary_key=True, index=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    workspace_role = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
