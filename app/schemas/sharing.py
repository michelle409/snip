from typing import Optional
from pydantic import BaseModel


class ShareLinkRequest(BaseModel):
    user_email: str
    expires_in_days: Optional[int] = 30
