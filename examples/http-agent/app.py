"""Example: an existing agent exposed to DuplexAI over HTTP.

    uvicorn examples.http-agent.app:app --port 8090      (or: python examples/http-agent/app.py)

Point an agent at it with:

    "background_agent": {"type": "http", "endpoint": "http://<internal-host>:8090/"}

The endpoint must be an internal host (or be allowlisted in platform.yaml).
This toy agent answers from a fixed FAQ; replace ``answer_question`` with a call
into your own LangGraph graph, chain or service.
"""

from __future__ import annotations

import asyncio

from duplexai.agent import BackgroundAgent

FAQ = {
    "refund": "Refunds are issued to the original payment method within five business days.",
    "support hours": "Support is available on weekdays from 8 am to 6 pm Central European Time.",
}

agent = BackgroundAgent()


async def answer_question(question: str) -> tuple[str, float]:
    await asyncio.sleep(0.2)  # stands in for real work
    for key, answer in FAQ.items():
        if key in question.lower():
            return answer, 0.9
    return "I could not find that in the FAQ.", 0.2


@agent.task
async def handle(task: dict, progress) -> dict:
    question = task["input"]["user_request"]
    await progress("searching", "Looking through the FAQ", percent=40)
    answer, confidence = await answer_question(question)
    await progress("writing", "Preparing the answer", percent=90)
    return {"answer": answer, "key_findings": [], "confidence": confidence, "citations": []}


app = agent.asgi()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8090)
