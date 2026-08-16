from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessageChunk, AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph

from backend.chat_model import ChatOpenAIWithReasoning
from backend.prompt_loader import load_system_prompt


class ConversationState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    mode: str


class NovelAgent:
    def __init__(self, model: ChatOpenAIWithReasoning, checkpointer: BaseCheckpointSaver) -> None:
        self.model = model
        builder = StateGraph(ConversationState)
        builder.add_node("novel_writer", self._call_model)
        builder.add_edge(START, "novel_writer")
        builder.add_edge("novel_writer", END)
        self.graph: CompiledStateGraph = builder.compile(checkpointer=checkpointer)

    async def _call_model(self, state: ConversationState) -> dict[str, list[AnyMessage]]:
        prompt = load_system_prompt(state.get("mode", "draft"))
        response = await self.model.ainvoke([SystemMessage(content=prompt), *state["messages"]])
        return {"messages": [response]}

    async def stream(self, session_id: str, content: str, mode: str) -> AsyncIterator[AIMessageChunk]:
        config = {"configurable": {"thread_id": session_id}}
        async for message, metadata in self.graph.astream(
            {"messages": [HumanMessage(content=content)], "mode": mode},
            config=config,
            stream_mode="messages",
        ):
            if metadata.get("langgraph_node") == "novel_writer" and isinstance(message, AIMessageChunk):
                yield message
