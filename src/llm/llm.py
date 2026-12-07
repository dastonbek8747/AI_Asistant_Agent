from langchain_deepseek import ChatDeepSeek
from dotenv import load_dotenv
import os

load_dotenv()

DEEP_API_KEY = os.getenv("DEEPSEK_API_KEY")

deepseek_llm = ChatDeepSeek(
    model="deepseek-ai/deepseek-v4.1-flash-1017",
    api_key=DEEP_API_KEY,
    base_url="https://api-cdn.deploy.com/api/v1",
    temperature=0.3
)
