from llm.llm import deepseek_llm
from prompts.searcher_agent_prompt import SEARCHER_AGENT_PROMPT
from tools.search_tools import SEARCH_TOOLS
from langchain.agents import create_agent


async def chat_search_agent(task: str):
    agent = create_agent(model=deepseek_llm, system_prompt=SEARCHER_AGENT_PROMPT, tools=SEARCH_TOOLS)
    response = await agent.ainvoke({"messages": {"role": "user", "content": str(task)}})
    return response['messages'][-1].content


import asyncio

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
#             response = await chat_search_agent(user_input)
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
