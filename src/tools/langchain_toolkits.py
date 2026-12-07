from langchain_community.agent_toolkits.file_management.toolkit import FileManagementToolkit
from langchain_community.agent_toolkits.playwright.toolkit import PlayWrightBrowserToolkit
from langchain_community.document_loaders import PyPDFLoader, UnstructuredExcelLoader, UnstructuredWordDocumentLoader, \
    UnstructuredPowerPointLoader, UnstructuredImageLoader

from langchain_community.agent_toolkits.multion.toolkit import MultionToolkit
from langchain_community.tools.playwright.utils import create_async_playwright_browser

file_management_toolkit = FileManagementToolkit(root_dir="../static/")
FILE_TOOLS = file_management_toolkit.get_tools()
# file managment tools
create_browser = create_async_playwright_browser()
playwright_toolkit = PlayWrightBrowserToolkit(async_browser=create_browser)
PLAYWRIGHT_TOOLS = playwright_toolkit.get_tools()
#  brauzer tools
multion_toolkit = MultionToolkit()
MULTION_TOOls = multion_toolkit.get_tools()


#  multion tools
# print(MULTION_TOOls)
# print(FILE_TOOLS)
# print(PLAYWRIGHT_TOOLS)


def pypdf_loader(file_path: str):
    "Read pdf file using 'pypdf' library. And return a file object. "
    loader = PyPDFLoader(file_path)
    doc = loader.load()
    return doc


def word_file_loader(file_path: str):
    "Read word file and return a list of words."
    loader = UnstructuredWordDocumentLoader(file_path)
    doc = loader.load()
    return doc


def image_loader(file_path: str):
    "Read image file and return a list of images. "
    loader = UnstructuredImageLoader(file_path)
    doc = loader.load()
    return doc


def power_point_loader(file_path: str):
    "Read power_point file and return a list of power_points."
    loader = UnstructuredPowerPointLoader(file_path)
    doc = loader.load()
    return doc


def excel_loader(file_path: str):
    "Read excel file and return a list of excels."
    loader = UnstructuredExcelLoader(file_path)
    doc = loader.load()
    return doc


ADDINTIONAL_TOOLS = [pypdf_loader, word_file_loader, image_loader, power_point_loader, excel_loader]
