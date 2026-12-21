from pydantic import BaseModel


class SignupRequest(BaseModel):
    full_name: str
    work_email: str
    workspace_name: str
    company_email_domain: str
    password: str


class SignupResponse(BaseModel):
    message: str
    tenant_id: int


class LoginRequest(BaseModel):
    email: str
    password: str


class LoginResponse(BaseModel):
    token: str
    role: str
    must_set_password: bool


class VerifyOtpRequest(BaseModel):
    email: str
    otp_code: str


class ResetPasswordRequest(BaseModel):
    email: str


class ResetPasswordConfirmRequest(BaseModel):
    email: str
    otp_code: str
    new_password: str


class ResetPasswordMagicLinkConfirmRequest(BaseModel):
    token: str
    new_password: str
