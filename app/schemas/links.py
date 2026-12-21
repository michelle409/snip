from typing import Optional
from pydantic import BaseModel


class CreateLinkRequest(BaseModel):
    destination_url: str
    code: Optional[str] = None
    title: Optional[str] = None


class UpdateLinkRequest(BaseModel):
    destination_url: Optional[str] = None
    title: Optional[str] = None
