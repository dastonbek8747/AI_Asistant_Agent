
from pathlib import Path

from langchain_community.agent_toolkits.file_management.toolkit import (
    FileManagementToolkit,
)
from langchain_community.document_loaders import (
    PyPDFLoader,
    UnstructuredExcelLoader,
    UnstructuredWordDocumentLoader,
    UnstructuredPowerPointLoader,
    UnstructuredImageLoader,
)

# --------------------------------------------------
# DIRECTORIES
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parents[1] / "static"
BASE_DIR.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------
# FILE TOOLS
# --------------------------------------------------

file_management_toolkit = FileManagementToolkit(
    root_dir=str(BASE_DIR)
)

FILE_TOOLS = file_management_toolkit.get_tools()

# --------------------------------------------------
# BROWSER TOOLS
# Importing tools does NOT start Chromium.
# --------------------------------------------------

from tools.browser_tools import BRAUZER_TOOLS

PLAYWRIGHT_TOOLS = BRAUZER_TOOLS

# --------------------------------------------------
# MULTION TOOLS (OPTIONAL)
# --------------------------------------------------

MULTION_TOOLS = []

try:
    from langchain_community.agent_toolkits.multion.toolkit import (
        MultionToolkit,
    )

    multion_toolkit = MultionToolkit()
    MULTION_TOOLS = multion_toolkit.get_tools()

except Exception as exc:
    print(f"Multion unavailable: {type(exc).__name__}: {exc}")

MULTION_TOOls = MULTION_TOOLS

# --------------------------------------------------
# DOCUMENT LOADERS
# --------------------------------------------------

def pypdf_loader(file_path: str):
    """Read PDF file."""
    return PyPDFLoader(file_path).load()


def word_file_loader(file_path: str):
    """Read Word document."""
    return UnstructuredWordDocumentLoader(file_path).load()


def image_loader(file_path: str):
    """Read image file."""
    return UnstructuredImageLoader(file_path).load()


def power_point_loader(file_path: str):
    """Read PowerPoint file."""
    return UnstructuredPowerPointLoader(file_path).load()


def excel_loader(file_path: str):
    """Read Excel file."""
    return UnstructuredExcelLoader(file_path).load()


ADDITIONAL_TOOLS = [
    pypdf_loader,
    word_file_loader,
    image_loader,
    power_point_loader,
    excel_loader,
]

# Keep old variable name for compatibility.
ADDINTIONAL_TOOLS = ADDITIONAL_TOOLS
