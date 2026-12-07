
from datetime import datetime

from pydantic import BaseModel, EmailStr, ConfigDict, Field


# =====================================================
# BASE CONFIG
# =====================================================

class BaseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# =====================================================
# USER SCHEMAS
# =====================================================

class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    password: str | None = Field(
        default=None,
        min_length=8,
        max_length=128
    )


class UserResponse(BaseSchema):
    id: int
    email: EmailStr


# =====================================================
# CREATING FILE SCHEMAS
# =====================================================

class CreatingFileCreate(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    file_path: str = Field(min_length=1, max_length=2048)


class CreatingFileUpdate(BaseModel):
    file_name: str | None = Field(default=None, max_length=255)
    file_path: str | None = Field(default=None, max_length=2048)


class CreatingFileResponse(BaseSchema):
    id: int
    user_id: int
    file_name: str
    file_path: str
    creating_date: datetime


class CreatingFileListResponse(BaseModel):
    total: int
    files: list[CreatingFileResponse]


# =====================================================
# UPLOADING FILE SCHEMAS
# =====================================================

class UploadingFileCreate(BaseModel):
    file_name: str = Field(min_length=1, max_length=255)
    file_path: str = Field(min_length=1, max_length=2048)


class UploadingFileUpdate(BaseModel):
    file_name: str | None = Field(default=None, max_length=255)
    file_path: str | None = Field(default=None, max_length=2048)


class UploadingFileResponse(BaseSchema):
    id: int
    user_id: int
    file_name: str
    file_path: str
    creating_date: datetime


class UploadingFileListResponse(BaseModel):
    total: int
    files: list[UploadingFileResponse]
