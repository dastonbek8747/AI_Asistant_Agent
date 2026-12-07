from __future__ import annotations

import os
import logging

from dotenv import load_dotenv

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    async_sessionmaker,
    AsyncSession,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool


# ============================================================
# ENVIRONMENT
# ============================================================

load_dotenv()

logger = logging.getLogger(__name__)

DB_URL = os.getenv("DATABASE_URL")

if not DB_URL:
    raise ValueError(
        "DATABASE_URL environment variable is not set."
    )


# ============================================================
# BASE MODEL
# ============================================================

class BASE(DeclarativeBase):
    pass


# ============================================================
# DATABASE ENGINE
# ============================================================

engine = create_async_engine(
    DB_URL,
    echo=False,
    pool_pre_ping=True,
    poolclass=NullPool,
)


# ============================================================
# ASYNC SESSION
# ============================================================

local_session = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


# ============================================================
# DATABASE DEPENDENCY
# ============================================================

async def get_db():
    async with local_session() as db:
        yield db


# ============================================================
# INITIALIZE DATABASE TABLES
# ============================================================

async def init_db() -> None:
    """
    Import all SQLAlchemy models and create missing tables.
    """

    # Muhim: modellar BASE.metadata ga ro'yxatdan o'tishi kerak.
    # Agar models.py ichida boshqa modullar ham bo'lsa,
    # ularni ham shu yerda import qilish kerak.
    from database import models  # noqa: F401

    async with engine.begin() as connection:
        await connection.run_sync(
            BASE.metadata.create_all
        )

    logger.info(
        "Database tables initialized successfully."
    )


# ============================================================
# CLOSE DATABASE
# ============================================================

async def close_db() -> None:
    await engine.dispose()