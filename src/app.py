from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid

from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

from argon2 import PasswordHasher
from argon2.exceptions import (
    VerifyMismatchError,
    VerificationError,
    InvalidHashError,
)

# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

logger = logging.getLogger("AgentSpace")


# ============================================================
# STREAMLIT CONFIGURATION
# ============================================================

APP_TITLE = "AgentSpace"

st.set_page_config(
    page_title=APP_TITLE,
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ============================================================
# PROJECT IMPORTS
# ============================================================

from database.database_conn import (
    local_session,
    init_db,
)

from database.session_db import (
    create_user,
    get_user_by_email,
    create_uploading_file,
    get_user_uploading_files,
    get_user_creating_files,
    delete_uploading_file,
    delete_creating_file,
    get_user_file_statistics,
    DuplicateEmailError,
    DatabaseError,
)

from graph.node import run_supervisor


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = STATIC_DIR / "uploading_files"
CHAT_HISTORY_DIR = STATIC_DIR / "chat_histories"

MAX_UPLOAD_SIZE_MB = 50

PASSWORD_HASHER = PasswordHasher()

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# ASYNC HELPER
# ============================================================

def run_async(coroutine: Any) -> Any:
    """
    Run an async function from Streamlit.
    """

    return asyncio.run(coroutine)


# ============================================================
# DATABASE INITIALIZATION
# ============================================================

@st.cache_resource(show_spinner="Database jadvallari tekshirilmoqda...")
def initialize_database() -> bool:
    """
    Initialize database only once per Streamlit server process.
    """

    try:
        run_async(init_db())

        logger.info(
            "Database initialized successfully."
        )

        return True

    except Exception:
        logger.exception(
            "DATABASE INITIALIZATION ERROR"
        )

        raise


try:
    initialize_database()

except Exception as exc:
    st.error(
        "PostgreSQL bazasini ishga tushirishda xatolik yuz berdi."
    )

    st.code(
        f"{type(exc).__name__}: {exc}"
    )

    st.stop()


# ============================================================
# CUSTOM CSS
# ============================================================

st.markdown(
    """
    <style>
    .stApp {
        background: #0f1117;
        color: #f5f5f5;
    }

    [data-testid="stSidebar"] {
        background: #171a23;
        border-right: 1px solid #292d39;
    }

    [data-testid="stSidebar"] > div:first-child {
        padding-top: 1.2rem;
    }

    .block-container {
        max-width: 1250px;
        padding-top: 1.8rem;
        padding-bottom: 5rem;
    }

    .app-logo {
        font-size: 25px;
        font-weight: 800;
        color: #ffffff;
        letter-spacing: -0.5px;
    }

    .app-subtitle {
        color: #9299aa;
        font-size: 12px;
        margin-top: 4px;
        margin-bottom: 25px;
    }

    .section-title {
        color: #8d95a8;
        font-size: 11px;
        font-weight: 800;
        letter-spacing: 1px;
        margin-top: 25px;
        margin-bottom: 10px;
    }

    .auth-card {
        background: #191d28;
        border: 1px solid #2b3040;
        border-radius: 18px;
        padding: 30px;
        margin-bottom: 20px;
    }

    .auth-logo {
        text-align: center;
        font-size: 30px;
        font-weight: 800;
        color: #ffffff;
    }

    .auth-description {
        text-align: center;
        color: #9299aa;
        font-size: 13px;
        margin-top: 8px;
    }

    .welcome-container {
        text-align: center;
        padding-top: 100px;
        padding-bottom: 35px;
    }

    .welcome-icon {
        font-size: 65px;
        margin-bottom: 15px;
    }

    .welcome-title {
        color: #ffffff;
        font-size: 30px;
        font-weight: 800;
    }

    .welcome-description {
        color: #9299aa;
        font-size: 14px;
        margin-top: 10px;
    }

    .stButton > button {
        border-radius: 9px;
        min-height: 40px;
        font-weight: 600;
    }

    [data-testid="stChatMessage"] {
        background: #191d28;
        border: 1px solid #292d39;
        border-radius: 14px;
        padding: 15px;
        margin-bottom: 12px;
    }

    .stTextInput input {
        background-color: #171a23;
        color: white;
        border-radius: 9px;
    }

    footer {
        visibility: hidden;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================
# SESSION STATE
# ============================================================

def initialize_session_state() -> None:

    defaults = {
        "authenticated": False,
        "user_id": None,
        "user_email": None,
        "current_page": "Chat",
        "current_chat_id": None,
        "chats": {},
        "processed_uploads": [],
    }

    for key, value in defaults.items():

        if key not in st.session_state:
            st.session_state[key] = value


initialize_session_state()


# ============================================================
# PASSWORD HELPERS
# ============================================================

def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def verify_password(
    password: str,
    hashed_password: str,
) -> bool:

    try:
        return PASSWORD_HASHER.verify(
            hashed_password,
            password,
        )

    except (
        VerifyMismatchError,
        VerificationError,
        InvalidHashError,
    ):
        return False


# ============================================================
# EMAIL VALIDATION
# ============================================================

def validate_email(email: str) -> bool:

    pattern = (
        r"^[A-Za-z0-9._%+-]+@"
        r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
    )

    return bool(re.match(pattern, email))


# ============================================================
# DATABASE FUNCTIONS
# ============================================================

async def register_user_db(
    email: str,
    password: str,
):

    async with local_session() as db:

        return await create_user(
            db=db,
            email=email,
            hashed_password=hash_password(password),
        )


async def authenticate_user_db(
    email: str,
    password: str,
):

    async with local_session() as db:

        user = await get_user_by_email(
            db=db,
            email=email,
        )

        if user is None:
            return None

        if not verify_password(
            password,
            user.hashed_password,
        ):
            return None

        return {
            "id": user.id,
            "email": user.email,
        }


async def get_user_files_db(user_id: int):

    async with local_session() as db:

        uploading_files = await get_user_uploading_files(
            db=db,
            user_id=user_id,
        )

        creating_files = await get_user_creating_files(
            db=db,
            user_id=user_id,
        )

        statistics = await get_user_file_statistics(
            db=db,
            user_id=user_id,
        )

        return {
            "uploading_files": uploading_files,
            "creating_files": creating_files,
            "statistics": statistics,
        }


async def save_uploading_file_db(
    user_id: int,
    file_name: str,
    file_path: str,
):

    async with local_session() as db:

        return await create_uploading_file(
            db=db,
            user_id=user_id,
            file_name=file_name,
            file_path=file_path,
        )


async def delete_uploading_file_db(
    file_id: int,
    user_id: int,
):

    async with local_session() as db:

        return await delete_uploading_file(
            db=db,
            file_id=file_id,
            user_id=user_id,
        )


async def delete_creating_file_db(
    file_id: int,
    user_id: int,
):

    async with local_session() as db:

        return await delete_creating_file(
            db=db,
            file_id=file_id,
            user_id=user_id,
        )


# ============================================================
# CHAT HISTORY STORAGE
# ============================================================

def get_chat_history_path(user_id: int) -> Path:

    return CHAT_HISTORY_DIR / f"user_{user_id}.json"


def load_chat_history(user_id: int) -> dict:

    history_path = get_chat_history_path(user_id)

    if not history_path.exists():
        return {}

    try:

        with open(
            history_path,
            "r",
            encoding="utf-8",
        ) as file:

            data = json.load(file)

        if isinstance(data, dict):
            return data

        return {}

    except (OSError, json.JSONDecodeError):

        logger.exception(
            "CHAT HISTORY LOAD ERROR"
        )

        return {}


def save_chat_history() -> None:

    user_id = st.session_state.user_id

    if user_id is None:
        return

    history_path = get_chat_history_path(user_id)

    temporary_path = history_path.with_suffix(".tmp")

    try:

        with open(
            temporary_path,
            "w",
            encoding="utf-8",
        ) as file:

            json.dump(
                st.session_state.chats,
                file,
                ensure_ascii=False,
                indent=4,
            )

        temporary_path.replace(history_path)

    except OSError:

        logger.exception(
            "CHAT HISTORY SAVE ERROR"
        )


def restore_user_session(user: dict) -> None:

    st.session_state.authenticated = True
    st.session_state.user_id = user["id"]
    st.session_state.user_email = user["email"]

    st.session_state.current_page = "Chat"
    st.session_state.current_chat_id = None

    st.session_state.chats = load_chat_history(
        user["id"]
    )

    st.session_state.processed_uploads = []


# ============================================================
# LOGOUT
# ============================================================

def logout() -> None:

    save_chat_history()

    st.session_state.authenticated = False
    st.session_state.user_id = None
    st.session_state.user_email = None

    st.session_state.current_chat_id = None
    st.session_state.current_page = "Chat"

    st.session_state.chats = {}
    st.session_state.processed_uploads = []

    st.rerun()


# ============================================================
# LOGIN AND REGISTER PAGE
# ============================================================

def login_page() -> None:

    st.markdown(
        """
        <div class="auth-card">
            <div class="auth-logo">🤖 AgentSpace</div>
            <div class="auth-description">
                Your personal AI workspace
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _, center, _ = st.columns([1, 1.2, 1])

    with center:

        login_tab, register_tab = st.tabs(
            ["Login", "Register"]
        )

        # ----------------------------------------------------
        # LOGIN
        # ----------------------------------------------------

        with login_tab:

            st.subheader("Welcome back")

            email = st.text_input(
                "Email address",
                placeholder="example@gmail.com",
                key="login_email",
            )

            password = st.text_input(
                "Password",
                type="password",
                placeholder="Enter your password",
                key="login_password",
            )

            if st.button(
                "Login",
                use_container_width=True,
                key="login_button",
            ):

                email = email.strip().lower()

                if not email or not password:

                    st.warning(
                        "Email va password kiriting."
                    )

                else:

                    try:

                        user = run_async(
                            authenticate_user_db(
                                email,
                                password,
                            )
                        )

                        if user is None:

                            st.error(
                                "Email yoki password noto'g'ri."
                            )

                        else:

                            restore_user_session(user)

                            st.success(
                                "Login muvaffaqiyatli!"
                            )

                            st.rerun()

                    except Exception as exc:

                        logger.exception(
                            "LOGIN ERROR"
                        )

                        st.error(
                            f"Login xatoligi: "
                            f"{type(exc).__name__}: {exc}"
                        )

        # ----------------------------------------------------
        # REGISTER
        # ----------------------------------------------------

        with register_tab:

            st.subheader("Create an account")

            register_email = st.text_input(
                "Email address",
                placeholder="example@gmail.com",
                key="register_email",
            )

            register_password = st.text_input(
                "Password",
                type="password",
                placeholder="At least 8 characters",
                key="register_password",
            )

            confirm_password = st.text_input(
                "Confirm password",
                type="password",
                placeholder="Repeat your password",
                key="confirm_password",
            )

            if st.button(
                "Create account",
                use_container_width=True,
                key="register_button",
            ):

                email = register_email.strip().lower()

                if (
                    not email
                    or not register_password
                    or not confirm_password
                ):

                    st.warning(
                        "Barcha maydonlarni to'ldiring."
                    )

                elif not validate_email(email):

                    st.warning(
                        "Email manzil noto'g'ri."
                    )

                elif len(register_password) < 8:

                    st.warning(
                        "Password kamida 8 ta belgidan iborat bo'lishi kerak."
                    )

                elif register_password != confirm_password:

                    st.warning(
                        "Passwordlar bir xil emas."
                    )

                else:

                    try:

                        run_async(
                            register_user_db(
                                email,
                                register_password,
                            )
                        )

                        st.success(
                            "Account yaratildi! Endi Login qiling."
                        )

                    except DuplicateEmailError:

                        st.error(
                            "Bu email bilan account mavjud."
                        )

                    except DatabaseError as exc:

                        st.error(
                            f"Database xatoligi: {exc}"
                        )

                    except Exception as exc:

                        logger.exception(
                            "REGISTER ERROR"
                        )

                        st.error(
                            f"Register xatoligi: "
                            f"{type(exc).__name__}: {exc}"
                        )


# ============================================================
# CHAT MANAGEMENT
# ============================================================

def create_new_chat() -> None:

    chat_id = str(uuid.uuid4())

    st.session_state.chats[chat_id] = {
        "id": chat_id,
        "title": "New Chat",
        "messages": [],
        "created_at": datetime.now().isoformat(),
    }

    st.session_state.current_chat_id = chat_id
    st.session_state.current_page = "Chat"

    save_chat_history()

    st.rerun()


def get_current_chat() -> dict | None:

    chat_id = st.session_state.current_chat_id

    if not chat_id:
        return None

    return st.session_state.chats.get(chat_id)


def update_chat_title(
    chat_id: str,
    message: str,
) -> None:

    chat = st.session_state.chats.get(chat_id)

    if not chat:
        return

    if chat.get("title") == "New Chat":

        title = message.strip().replace("\n", " ")

        if len(title) > 35:
            title = title[:35] + "..."

        chat["title"] = title or "New Chat"


def delete_chat(chat_id: str) -> None:

    st.session_state.chats.pop(
        chat_id,
        None,
    )

    if st.session_state.current_chat_id == chat_id:
        st.session_state.current_chat_id = None

    save_chat_history()

    st.rerun()


# ============================================================
# SIDEBAR
# ============================================================

def render_sidebar() -> None:

    with st.sidebar:

        st.markdown(
            """
            <div class="app-logo">🤖 AgentSpace</div>
            <div class="app-subtitle">
                Your personal AI workspace
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.button(
            "＋ New Chat",
            use_container_width=True,
            type="primary",
            key="new_chat_button",
        ):
            create_new_chat()

        st.markdown(
            '<div class="section-title">WORKSPACE</div>',
            unsafe_allow_html=True,
        )

        if st.button(
            "💬 Chat",
            use_container_width=True,
            key="sidebar_chat",
        ):

            st.session_state.current_page = "Chat"
            st.rerun()

        if st.button(
            "📁 Files",
            use_container_width=True,
            key="sidebar_files",
        ):

            st.session_state.current_page = "Files"
            st.rerun()

        if st.button(
            "📄 Creating Files",
            use_container_width=True,
            key="sidebar_creating_files",
        ):

            st.session_state.current_page = "Creating Files"
            st.rerun()

        # ----------------------------------------------------
        # CHAT HISTORY
        # ----------------------------------------------------

        st.markdown(
            '<div class="section-title">CHAT HISTORY</div>',
            unsafe_allow_html=True,
        )

        chats = list(
            st.session_state.chats.values()
        )

        chats.sort(
            key=lambda item: item.get("created_at", ""),
            reverse=True,
        )

        if not chats:

            st.caption(
                "Hozircha chatlar mavjud emas."
            )

        else:

            for chat in chats:

                chat_id = chat["id"]
                title = chat.get("title", "New Chat")

                col1, col2 = st.columns([5, 1])

                with col1:

                    if st.button(
                        f"💬 {title}",
                        key=f"history_{chat_id}",
                        use_container_width=True,
                    ):

                        st.session_state.current_chat_id = chat_id
                        st.session_state.current_page = "Chat"

                        st.rerun()

                with col2:

                    if st.button(
                        "⋮",
                        key=f"delete_chat_button_{chat_id}",
                    ):

                        st.session_state[
                            f"confirm_delete_chat_{chat_id}"
                        ] = True

                if st.session_state.get(
                    f"confirm_delete_chat_{chat_id}",
                    False,
                ):

                    st.warning(
                        f"'{title}' chatini o'chirmoqchimisiz?"
                    )

                    yes_col, no_col = st.columns(2)

                    with yes_col:

                        if st.button(
                            "Ha",
                            key=f"yes_delete_chat_{chat_id}",
                        ):
                            delete_chat(chat_id)

                    with no_col:

                        if st.button(
                            "Yo'q",
                            key=f"no_delete_chat_{chat_id}",
                        ):

                            st.session_state[
                                f"confirm_delete_chat_{chat_id}"
                            ] = False

                            st.rerun()

        # ----------------------------------------------------
        # USER PROFILE
        # ----------------------------------------------------

        st.divider()

        st.caption(
            f"👤 {st.session_state.user_email}"
        )

        if st.button(
            "↪ Logout",
            use_container_width=True,
            key="logout_button",
        ):
            logout()


# ============================================================
# SUPERVISOR EXECUTION
# ============================================================

async def execute_supervisor(
    prompt: str,
    thread_id: str,
) -> str:

    return await run_supervisor(
        request=prompt,
        thread_id=thread_id,
    )


def run_ai_agent(
    prompt: str,
    chat_id: str,
) -> str:

    user_id = st.session_state.user_id

    thread_id = f"user_{user_id}_chat_{chat_id}"

    result = run_async(
        execute_supervisor(
            prompt=prompt,
            thread_id=thread_id,
        )
    )

    if isinstance(result, str):
        return result

    return str(result)


# ============================================================
# CHAT PAGE
# ============================================================

def chat_page() -> None:

    st.title("AI Assistant")

    st.caption(
        "Ask questions, search the web, control browser and work with files."
    )

    chat = get_current_chat()

    # --------------------------------------------------------
    # EMPTY CHAT
    # --------------------------------------------------------

    if chat is None:

        st.markdown(
            """
            <div class="welcome-container">
                <div class="welcome-icon">🤖</div>
                <div class="welcome-title">
                    How can I help you today?
                </div>
                <div class="welcome-description">
                    Ask anything or give your AI agents a task.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        if st.button(
            "＋ Start new chat",
            type="primary",
        ):
            create_new_chat()

        return

    # --------------------------------------------------------
    # DISPLAY MESSAGES
    # --------------------------------------------------------

    for message in chat.get("messages", []):

        role = message.get("role", "assistant")
        content = message.get("content", "")

        with st.chat_message(role):
            st.markdown(content)

    # --------------------------------------------------------
    # CHAT INPUT
    # --------------------------------------------------------

    user_prompt = st.chat_input(
        "Message AgentSpace..."
    )

    if not user_prompt:
        return

    chat_id = chat["id"]

    chat["messages"].append(
        {
            "role": "user",
            "content": user_prompt,
            "created_at": datetime.now().isoformat(),
        }
    )

    update_chat_title(
        chat_id,
        user_prompt,
    )

    save_chat_history()

    with st.chat_message("user"):
        st.markdown(user_prompt)

    with st.chat_message("assistant"):

        with st.spinner(
            "AI agentlar vazifani bajarmoqda..."
        ):

            try:

                response = run_ai_agent(
                    prompt=user_prompt,
                    chat_id=chat_id,
                )

                if not response:
                    response = "Agentlardan javob kelmadi."

                st.markdown(response)

            except Exception as exc:

                logger.exception(
                    "SUPERVISOR EXECUTION ERROR"
                )

                response = (
                    "Agent ishlashida xatolik yuz berdi:\n\n"
                    f"`{type(exc).__name__}: {exc}`"
                )

                st.error(response)

    chat["messages"].append(
        {
            "role": "assistant",
            "content": response,
            "created_at": datetime.now().isoformat(),
        }
    )

    save_chat_history()


# ============================================================
# FILE STORAGE
# ============================================================

def save_uploaded_file(
    uploaded_file: Any,
    user_id: int,
) -> None:

    original_name = Path(
        uploaded_file.name
    ).name

    extension = Path(
        original_name
    ).suffix

    unique_name = (
        f"{user_id}_{uuid.uuid4().hex}{extension}"
    )

    file_path = UPLOAD_DIR / unique_name

    try:

        with open(
            file_path,
            "wb",
        ) as file:

            file.write(
                uploaded_file.getbuffer()
            )

        run_async(
            save_uploading_file_db(
                user_id=user_id,
                file_name=original_name,
                file_path=str(file_path),
            )
        )

    except Exception:

        file_path.unlink(missing_ok=True)

        raise


def delete_physical_upload(file_path: str) -> bool:

    try:

        path = Path(file_path).resolve()
        upload_root = UPLOAD_DIR.resolve()

        if not path.is_relative_to(upload_root):

            logger.warning(
                "Blocked file deletion outside upload directory: %s",
                path,
            )

            return False

        if path.is_file():
            path.unlink()

        return True

    except OSError:

        logger.exception(
            "PHYSICAL FILE DELETE ERROR"
        )

        return False


# ============================================================
# FILES PAGE
# ============================================================

def files_page() -> None:

    st.title("📁 Files")

    st.caption(
        "Upload and manage your personal files."
    )

    user_id = st.session_state.user_id

    # --------------------------------------------------------
    # UPLOAD
    # --------------------------------------------------------

    st.subheader("Upload files")

    uploaded_files = st.file_uploader(
        "Select files to upload",
        accept_multiple_files=True,
        key="file_uploader",
    )

    if uploaded_files:

        if st.button(
            "⬆ Upload selected files",
            type="primary",
            key="save_uploaded_files",
        ):

            successful_uploads = 0

            for uploaded_file in uploaded_files:

                if (
                    uploaded_file.size
                    > MAX_UPLOAD_SIZE_MB * 1024 * 1024
                ):

                    st.error(
                        f"{uploaded_file.name}: "
                        f"fayl hajmi {MAX_UPLOAD_SIZE_MB} MB dan katta."
                    )

                    continue

                file_signature = (
                    f"{uploaded_file.name}:"
                    f"{uploaded_file.size}:"
                    f"{uploaded_file.file_id}"
                )

                if (
                    file_signature
                    in st.session_state.processed_uploads
                ):
                    continue

                try:

                    save_uploaded_file(
                        uploaded_file,
                        user_id,
                    )

                    st.session_state.processed_uploads.append(
                        file_signature
                    )

                    successful_uploads += 1

                    st.success(
                        f"{uploaded_file.name} yuklandi."
                    )

                except Exception as exc:

                    logger.exception(
                        "FILE UPLOAD ERROR"
                    )

                    st.error(
                        f"{uploaded_file.name}: {exc}"
                    )

            if successful_uploads:
                st.rerun()

    st.divider()

    # --------------------------------------------------------
    # FILE STATISTICS AND LIST
    # --------------------------------------------------------

    try:

        data = run_async(
            get_user_files_db(user_id)
        )

        stats = data["statistics"]

        col1, col2, col3 = st.columns(3)

        col1.metric(
            "Uploaded Files",
            stats["uploaded_files"],
        )

        col2.metric(
            "Created Files",
            stats["created_files"],
        )

        col3.metric(
            "Total Files",
            stats["total_files"],
        )

        st.divider()

        st.subheader("Your uploaded files")

        files = data["uploading_files"]

        if not files:

            st.info(
                "Hozircha yuklangan fayllar mavjud emas."
            )

        else:

            for file_record in files:

                with st.container(border=True):

                    col1, col2, col3 = st.columns(
                        [5, 2, 1]
                    )

                    with col1:

                        st.markdown(
                            f"📄 **{file_record.file_name}**"
                        )

                        st.caption(
                            "Uploaded file"
                        )

                    with col2:

                        file_path = Path(
                            file_record.file_path
                        )

                        if file_path.is_file():

                            with open(
                                file_path,
                                "rb",
                            ) as file:

                                file_bytes = file.read()

                            st.download_button(
                                "Download",
                                data=file_bytes,
                                file_name=file_record.file_name,
                                key=f"download_upload_{file_record.id}",
                            )

                        else:

                            st.caption(
                                "Fayl serverda topilmadi."
                            )

                    with col3:

                        if st.button(
                            "🗑️",
                            key=f"delete_upload_{file_record.id}",
                        ):

                            try:

                                deleted = run_async(
                                    delete_uploading_file_db(
                                        file_id=file_record.id,
                                        user_id=user_id,
                                    )
                                )

                                if deleted:

                                    delete_physical_upload(
                                        file_record.file_path
                                    )

                                    st.success(
                                        "Fayl o'chirildi."
                                    )

                                    st.rerun()

                                else:

                                    st.warning(
                                        "Fayl yozuvi topilmadi."
                                    )

                            except Exception as exc:

                                logger.exception(
                                    "FILE DELETE ERROR"
                                )

                                st.error(
                                    f"O'chirishda xatolik: {exc}"
                                )

    except Exception as exc:

        logger.exception(
            "FILES PAGE ERROR"
        )

        st.error(
            f"Fayllarni olishda xatolik: {exc}"
        )


# ============================================================
# CREATING FILES PAGE
# ============================================================

def creating_files_page() -> None:

    st.title("📄 Creating Files")

    st.caption(
        "AI agentlaringiz yaratgan fayllar."
    )

    user_id = st.session_state.user_id

    try:

        data = run_async(
            get_user_files_db(user_id)
        )

        files = data["creating_files"]
        stats = data["statistics"]

        # ----------------------------------------------------
        # STATISTICS
        # ----------------------------------------------------

        col1, col2 = st.columns(2)

        col1.metric(
            "Created Files",
            stats["created_files"],
        )

        col2.metric(
            "Uploaded Files",
            stats["uploaded_files"],
        )

        st.divider()

        if not files:

            st.info(
                "Hozircha AI tomonidan yaratilgan fayllar mavjud emas."
            )

            return

        # ----------------------------------------------------
        # CREATED FILE LIST
        # ----------------------------------------------------

        for file_record in files:

            with st.container(border=True):

                col1, col2, col3 = st.columns(
                    [5, 2, 1]
                )

                with col1:

                    st.markdown(
                        f"📄 **{file_record.file_name}**"
                    )

                    st.caption(
                        file_record.file_path
                    )

                with col2:

                    file_path = Path(
                        file_record.file_path
                    )

                    if file_path.is_file():

                        with open(
                            file_path,
                            "rb",
                        ) as file:

                            file_bytes = file.read()

                        st.download_button(
                            "Download",
                            data=file_bytes,
                            file_name=file_record.file_name,
                            key=f"download_created_{file_record.id}",
                        )

                    else:

                        st.caption(
                            "Fayl topilmadi."
                        )

                with col3:

                    if st.button(
                        "🗑️",
                        key=f"delete_created_{file_record.id}",
                    ):

                        try:

                            deleted = run_async(
                                delete_creating_file_db(
                                    file_id=file_record.id,
                                    user_id=user_id,
                                )
                            )

                            if deleted:

                                st.success(
                                    "Fayl yozuvi o'chirildi."
                                )

                                st.rerun()

                            else:

                                st.warning(
                                    "Fayl yozuvi topilmadi."
                                )

                        except Exception as exc:

                            logger.exception(
                                "CREATED FILE DELETE ERROR"
                            )

                            st.error(
                                f"O'chirishda xatolik: {exc}"
                            )

    except Exception as exc:

        logger.exception(
            "CREATING FILES PAGE ERROR"
        )

        st.error(
            f"Yaratilgan fayllarni olishda xatolik: {exc}"
        )


# ============================================================
# MAIN APPLICATION
# ============================================================

def main() -> None:

    if not st.session_state.authenticated:

        login_page()

        return

    render_sidebar()

    current_page = st.session_state.current_page

    if current_page == "Chat":

        chat_page()

    elif current_page == "Files":

        files_page()

    elif current_page == "Creating Files":

        creating_files_page()

    else:

        st.session_state.current_page = "Chat"

        st.rerun()


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()