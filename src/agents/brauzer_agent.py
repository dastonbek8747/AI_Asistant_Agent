import asyncio

from llm.llm import deepseek_llm
from prompts.brauzer_agent_prompt import BRAUZER_AGENT_SYSTEM_PROMPT
from tools.brauzer_tools import BRAUZER_TOOLS
from langchain.agents import create_agent


async def chat_brauzer_agent(task: str):
    agent = create_agent(model=deepseek_llm, system_prompt=BRAUZER_AGENT_SYSTEM_PROMPT, tools=BRAUZER_TOOLS)
    response = await agent.ainvoke({"messages": {"role": "user", "content": str(task)}})
    return response['messages'][-1].content
#
# import asyncio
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
#             response = await chat_brauzer_agent(user_input)
#
#             print("\n# VAZIFA NATIJASI\n")
#             print(response)
#
#         except KeyboardInterrupt:
#             print("\nAgent to'xtatildi.")
#             break
#
#         except Exception as e:
#             print(f"\nXATOLIK: {type(e).__name__}: {e}")
#
#
# if __name__ == "__main__":
#     asyncio.run(main())
