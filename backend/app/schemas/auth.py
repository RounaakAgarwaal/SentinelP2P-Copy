from pydantic import BaseModel, Field
import re
from pydantic import field_validator


class LoginRequest(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=128)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class RegisterCompanyRequest(BaseModel):
    company_name: str = Field(min_length=2, max_length=200)
    administrator_name: str = Field(min_length=2, max_length=200)
    business_email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=1024)
    password_confirmation: str = Field(min_length=12, max_length=1024)

    @field_validator("business_email")
    @classmethod
    def validate_business_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", normalized):
            raise ValueError("Enter a valid business email")
        return normalized


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", normalized):
            raise ValueError("Enter a valid business email")
        return normalized


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    password: str = Field(min_length=12, max_length=1024)
    password_confirmation: str = Field(min_length=12, max_length=1024)


class AuthResponse(BaseModel):
    authenticated: bool
    username: str | None = None
    role: str | None = None
    organization_id: str | None = None
