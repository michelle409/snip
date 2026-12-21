from typing import Optional
from pydantic import BaseModel


class AddUserRequest(BaseModel):
    full_name: str
    work_email: str
    role: str


class UserListItem(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    status: str
    last_login_at: Optional[str] = None


class DisableUserRequest(BaseModel):
    reason: str


class SetPasswordRequest(BaseModel):
    new_password: str


class AcceptInviteRequest(BaseModel):
    token: str
    password: str
