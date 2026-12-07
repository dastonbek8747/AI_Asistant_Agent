from llm.llm import deepseek_llm
from tools.word_tools import WORD_TOOLS
from tools.excell_tools import EXCELL_TOOLS
from tools.power_point_tools import POWERPOINT_TOOLS
from tools.pdf_tools import PDF_TOOLS
from tools.pandas_tools import PANDAS_TOOLS
from tools.langchain_toolkits import FILE_TOOLS
from langchain.agents import create_agent
from prompts.document_agent_prompt import DOCUMENT_AGENT_SYSTEM_PROMPT

ALL_TOOLS = WORD_TOOLS + EXCELL_TOOLS + POWERPOINT_TOOLS + PDF_TOOLS + PANDAS_TOOLS + FILE_TOOLS


async def chat_document_agent(task: str):
    "chat document agent"
    agent = create_agent(model=deepseek_llm, system_prompt=DOCUMENT_AGENT_SYSTEM_PROMPT, tools=ALL_TOOLS)
    response = await agent.ainvoke({"messages": {"role": "user", "content": str(task)}})
    return response['messages'][-1].content

#
# import asyncio
#
#
# async def main():
#     while True:
#         try:
#             user_input = input("\nREQUEST: ").strip()
#
#             if user_input.lower() in ("quit", "exit"):
#                 print("Agent to'xtatildi.")
#                 break
#
#             if not user_input:
#                 continue
#
#             response = await chat_document_agent(user_input)
#
#             print("\n# VAZIFA NATIJASI\n")
#             print(response)
#
#         except KeyboardInterrupt:
#             print("\nAgent to'xtatildi.")
#             break
#
#         except Exception as e:
#
#             print(f"\nXATOLIK: {type(e).__name__}: {e}")
#
#
# if __name__ == "__main__":
#     asyncio.run(main())
