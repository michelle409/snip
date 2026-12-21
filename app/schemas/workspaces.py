from typing import Optional
from pydantic import BaseModel


class CreateWorkspaceRequest(BaseModel):
    name: str
    description: Optional[str] = None


class AddWorkspaceMemberRequest(BaseModel):
    email: str
    workspace_role: str
