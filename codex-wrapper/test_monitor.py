import asyncio
import unittest
from types import SimpleNamespace as NS

from codex_config import Limits
from main import monitor

def event(method, **payload):
    return NS(method=method, payload=NS(**payload))

class FakeHandle:
    id = "turn"
    def __init__(self, events, hang=False):
        self.events, self.hang, self.interrupts = events, hang, 0
    async def stream(self):
        for item in self.events:
            yield item
        if self.hang:
            await asyncio.Event().wait()
    async def interrupt(self):
        self.interrupts += 1

class MonitorTests(unittest.IsolatedAsyncioTestCase):
    def record(self):
        return dict(items=0, reason=None, status="failed", usage=None, resolved_model=None, response=None)
    async def test_events_and_item_limit(self):
        item = NS(type="agentMessage", text="answer", phase="final_answer")
        events = [event("model/rerouted", turn_id="turn", to_model="resolved"),
                  event("item/completed", turn_id="turn", item=item),
                  event("turn/completed", turn=NS(id="turn", status="interrupted"))]
        handle, record = FakeHandle(events), self.record()
        await monitor(handle, Limits(1, 1, 100), record)
        self.assertEqual((record["resolved_model"], record["response"], record["reason"], handle.interrupts), ("resolved", "answer", "max_items", 1))
    async def test_token_limit(self):
        total = NS(total_tokens=100, model_dump=lambda **kw: {"total_tokens": 100})
        events = [event("thread/tokenUsage/updated", turn_id="turn", token_usage=NS(total=total)),
                  event("turn/completed", turn=NS(id="turn", status="interrupted"))]
        handle, record = FakeHandle(events), self.record()
        await monitor(handle, Limits(5, 1, 100), record)
        self.assertEqual((record["reason"], record["usage"]["total_tokens"], handle.interrupts), ("max_total_tokens", 100, 1))
    async def test_timeout_when_silent(self):
        handle, record = FakeHandle([], hang=True), self.record()
        await monitor(handle, Limits(5, 0.01, 100), record)
        self.assertEqual((record["status"], record["reason"], handle.interrupts), ("interrupted", "timeout", 1))
    async def test_failed_turn(self):
        handle, record = FakeHandle([event("turn/completed", turn=NS(id="turn", status="failed", error=NS(message="failure")))]), self.record()
        with self.assertRaisesRegex(RuntimeError, "failure"):
            await monitor(handle, Limits(5, 1, 100), record)

if __name__ == "__main__":
    unittest.main()
