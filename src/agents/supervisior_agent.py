from llm.llm import deepseek_llm
from prompts.supervisior_agent_prompt import SUPERVISOR_AGENT_SYSTEM_PROMPT
from langchain.agents import create_agent
from langgraph.checkpoint.postgres import PostgresSaver
from dotenv import load_dotenv
import os

load_dotenv()

DB__URL = os.getenv("DATABASE_URL")


def chat_supervision_agent(request: str, thread_id: str):
    with PostgresSaver.from_conn_string(DB__URL) as postgres:
        postgres.setup()
        agent = create_agent(model=deepseek_llm, system_prompt=SUPERVISOR_AGENT_SYSTEM_PROMPT, checkpointer=postgres)
        response = agent.invoke({"messages": {"role": "user", "content": str(request)}},
                                config={"configurable": {"thread_id": thread_id}})
        return response['messages'][-1].content

#
# while True:
#     request = input("> ")
#     if request == "exit":
#         break
#     print(chat_supervision_agent(request, thread_id="daston8747"))
