
from __future__ import annotations

from typing import Any

from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Users, CreatingFiles, UploadingFiles


# ============================================================
# CUSTOM DATABASE EXCEPTIONS
# ============================================================

class DatabaseError(Exception):
    """General database error."""


class DuplicateEmailError(DatabaseError):
    """Email already exists."""


# ============================================================
# HELPERS
# ============================================================

def _pagination(skip: int = 0, limit: int = 100) -> tuple[int, int]:
    """Validate pagination parameters."""
    skip = max(0, skip)
    limit = min(max(1, limit), 500)
    return skip, limit


def _validate_update_data(
    data: dict[str, Any],
    allowed_fields: set[str],
) -> dict[str, Any]:
    """Allow only specified fields and ignore None values."""
    return {
        key: value
        for key, value in data.items()
        if key in allowed_fields and value is not None
    }


# ============================================================
# USERS CRUD
# ============================================================

async def create_user(
    db: AsyncSession,
    email: str,
    hashed_password: str,
) -> Users:
    """Create a new user."""

    existing_user = await get_user_by_email(db, email)

    if existing_user:
        raise DuplicateEmailError("This email is already registered.")

    user = Users(
        email=email,
        hashed_password=hashed_password,
    )

    try:
        db.add(user)
        await db.commit()
        await db.refresh(user)

        return user

    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateEmailError("This email is already registered.") from exc

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not create user.") from exc


async def get_user_by_id(
    db: AsyncSession,
    user_id: int,
) -> Users | None:
    """Get user by ID."""

    try:
        result = await db.execute(
            select(Users).where(Users.id == user_id)
        )

        return result.scalar_one_or_none()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get user.") from exc


async def get_user_by_email(
    db: AsyncSession,
    email: str,
) -> Users | None:
    """Get user by email."""

    try:
        result = await db.execute(
            select(Users).where(Users.email == email)
        )

        return result.scalar_one_or_none()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not find user by email.") from exc


async def get_all_users(
    db: AsyncSession,
    skip: int = 0,
    limit: int = 100,
) -> list[Users]:
    """Get all users with pagination."""

    skip, limit = _pagination(skip, limit)

    try:
        result = await db.execute(
            select(Users)
            .order_by(Users.id.desc())
            .offset(skip)
            .limit(limit)
        )

        return list(result.scalars().all())

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get users.") from exc


async def count_users(
    db: AsyncSession,
) -> int:
    """Count all users."""

    try:
        result = await db.execute(
            select(func.count(Users.id))
        )

        return result.scalar_one()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not count users.") from exc


async def update_user(
    db: AsyncSession,
    user_id: int,
    update_data: dict[str, Any],
) -> Users | None:
    """
    Update user information.

    Allowed fields:
        email
        hashed_password

    Important:
        Never pass a plain password here.
        Hash it before calling this function.
    """

    user = await get_user_by_id(db, user_id)

    if user is None:
        return None

    allowed_fields = {
        "email",
        "hashed_password",
    }

    data = _validate_update_data(
        update_data,
        allowed_fields,
    )

    if not data:
        return user

    try:
        # Check whether another user already uses this email.
        if "email" in data:
            existing_user = await get_user_by_email(
                db,
                data["email"],
            )

            if existing_user and existing_user.id != user_id:
                raise DuplicateEmailError(
                    "This email is already used by another user."
                )

        for key, value in data.items():
            setattr(user, key, value)

        await db.commit()
        await db.refresh(user)

        return user

    except DuplicateEmailError:
        await db.rollback()
        raise

    except IntegrityError as exc:
        await db.rollback()
        raise DuplicateEmailError("This email is already registered.") from exc

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not update user.") from exc


async def delete_user(
    db: AsyncSession,
    user_id: int,
) -> bool:
    """
    Delete a user and their database file records.

    This does not delete physical files from the server.
    """

    user = await get_user_by_id(db, user_id)

    if user is None:
        return False

    try:
        # Delete related database records first.
        await db.execute(
            select(CreatingFiles).where(
                CreatingFiles.user_id == user_id
            )
        )

        await db.execute(
            select(UploadingFiles).where(
                UploadingFiles.user_id == user_id
            )
        )

        # Delete file records.
        from sqlalchemy import delete

        await db.execute(
            delete(CreatingFiles).where(
                CreatingFiles.user_id == user_id
            )
        )

        await db.execute(
            delete(UploadingFiles).where(
                UploadingFiles.user_id == user_id
            )
        )

        # Delete user.
        await db.delete(user)

        await db.commit()

        return True

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not delete user.") from exc


# ============================================================
# CREATING FILES CRUD
# ============================================================

async def create_creating_file(
    db: AsyncSession,
    user_id: int,
    file_name: str,
    file_path: str,
) -> CreatingFiles:
    """Save a newly created file record."""

    user = await get_user_by_id(db, user_id)

    if user is None:
        raise DatabaseError("User does not exist.")

    file = CreatingFiles(
        user_id=user_id,
        file_name=file_name,
        file_path=file_path,
    )

    try:
        db.add(file)
        await db.commit()
        await db.refresh(file)

        return file

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not create file record.") from exc


async def get_creating_file_by_id(
    db: AsyncSession,
    file_id: int,
    user_id: int,
) -> CreatingFiles | None:
    """Get a created file belonging to a specific user."""

    try:
        result = await db.execute(
            select(CreatingFiles).where(
                CreatingFiles.id == file_id,
                CreatingFiles.user_id == user_id,
            )
        )

        return result.scalar_one_or_none()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get created file.") from exc


async def get_user_creating_files(
    db: AsyncSession,
    user_id: int,
    skip: int = 0,
    limit: int = 100,
) -> list[CreatingFiles]:
    """Get all created files belonging to a user."""

    skip, limit = _pagination(skip, limit)

    try:
        result = await db.execute(
            select(CreatingFiles)
            .where(CreatingFiles.user_id == user_id)
            .order_by(CreatingFiles.id.desc())
            .offset(skip)
            .limit(limit)
        )

        return list(result.scalars().all())

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get user's created files.") from exc


async def count_user_creating_files(
    db: AsyncSession,
    user_id: int,
) -> int:
    """Count created files belonging to a user."""

    try:
        result = await db.execute(
            select(func.count(CreatingFiles.id)).where(
                CreatingFiles.user_id == user_id
            )
        )

        return result.scalar_one()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not count created files.") from exc


async def update_creating_file(
    db: AsyncSession,
    file_id: int,
    user_id: int,
    update_data: dict[str, Any],
) -> CreatingFiles | None:
    """Update a created file record owned by the user."""

    file = await get_creating_file_by_id(
        db,
        file_id,
        user_id,
    )

    if file is None:
        return None

    data = _validate_update_data(
        update_data,
        {"file_name", "file_path"},
    )

    if not data:
        return file

    try:
        for key, value in data.items():
            setattr(file, key, value)

        await db.commit()
        await db.refresh(file)

        return file

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not update created file.") from exc


async def delete_creating_file(
    db: AsyncSession,
    file_id: int,
    user_id: int,
) -> bool:
    """Delete a created file record owned by the user."""

    file = await get_creating_file_by_id(
        db,
        file_id,
        user_id,
    )

    if file is None:
        return False

    try:
        await db.delete(file)
        await db.commit()

        return True

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not delete created file.") from exc


# ============================================================
# UPLOADING FILES CRUD
# ============================================================

async def create_uploading_file(
    db: AsyncSession,
    user_id: int,
    file_name: str,
    file_path: str,
) -> UploadingFiles:
    """Save an uploaded file record."""

    user = await get_user_by_id(db, user_id)

    if user is None:
        raise DatabaseError("User does not exist.")

    file = UploadingFiles(
        user_id=user_id,
        file_name=file_name,
        file_path=file_path,
    )

    try:
        db.add(file)
        await db.commit()
        await db.refresh(file)

        return file

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not save uploaded file record.") from exc


async def get_uploading_file_by_id(
    db: AsyncSession,
    file_id: int,
    user_id: int,
) -> UploadingFiles | None:
    """Get an uploaded file belonging to a specific user."""

    try:
        result = await db.execute(
            select(UploadingFiles).where(
                UploadingFiles.id == file_id,
                UploadingFiles.user_id == user_id,
            )
        )

        return result.scalar_one_or_none()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get uploaded file.") from exc


async def get_user_uploading_files(
    db: AsyncSession,
    user_id: int,
    skip: int = 0,
    limit: int = 100,
) -> list[UploadingFiles]:
    """Get all uploaded files belonging to a user."""

    skip, limit = _pagination(skip, limit)

    try:
        result = await db.execute(
            select(UploadingFiles)
            .where(UploadingFiles.user_id == user_id)
            .order_by(UploadingFiles.id.desc())
            .offset(skip)
            .limit(limit)
        )

        return list(result.scalars().all())

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get user's uploaded files.") from exc


async def count_user_uploading_files(
    db: AsyncSession,
    user_id: int,
) -> int:
    """Count uploaded files belonging to a user."""

    try:
        result = await db.execute(
            select(func.count(UploadingFiles.id)).where(
                UploadingFiles.user_id == user_id
            )
        )

        return result.scalar_one()

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not count uploaded files.") from exc


async def update_uploading_file(
    db: AsyncSession,
    file_id: int,
    user_id: int,
    update_data: dict[str, Any],
) -> UploadingFiles | None:
    """Update an uploaded file record owned by the user."""

    file = await get_uploading_file_by_id(
        db,
        file_id,
        user_id,
    )

    if file is None:
        return None

    data = _validate_update_data(
        update_data,
        {"file_name", "file_path"},
    )

    if not data:
        return file

    try:
        for key, value in data.items():
            setattr(file, key, value)

        await db.commit()
        await db.refresh(file)

        return file

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not update uploaded file.") from exc


async def delete_uploading_file(
    db: AsyncSession,
    file_id: int,
    user_id: int,
) -> bool:
    """Delete an uploaded file record owned by the user."""

    file = await get_uploading_file_by_id(
        db,
        file_id,
        user_id,
    )

    if file is None:
        return False

    try:
        await db.delete(file)
        await db.commit()

        return True

    except SQLAlchemyError as exc:
        await db.rollback()
        raise DatabaseError("Could not delete uploaded file.") from exc


# ============================================================
# USER FILE STATISTICS
# ============================================================

async def get_user_file_statistics(
    db: AsyncSession,
    user_id: int,
) -> dict[str, int]:
    """Get uploaded and created file counts for a user."""

    try:
        created_count = await count_user_creating_files(
            db,
            user_id,
        )

        uploaded_count = await count_user_uploading_files(
            db,
            user_id,
        )

        return {
            "created_files": created_count,
            "uploaded_files": uploaded_count,
            "total_files": created_count + uploaded_count,
        }

    except DatabaseError:
        raise

    except SQLAlchemyError as exc:
        raise DatabaseError("Could not get file statistics.") from exc
