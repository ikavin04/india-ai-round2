"""Bounded, durable micro-batching for independent HTTP mutations.

A single worker combines queued operations into one SQLite transaction.
Each operation has its own savepoint, and no result is published before
the outer transaction commits. Other writers (including dispatch) use
the same database transaction lock.
"""
import asyncio
from .db import tx
from .security import fail


def execute_batch(operations):
    results = []
    with tx(write=True) as c:
        for operation in operations:
            c.execute("SAVEPOINT request_write")
            try:
                result = operation(c)
            except Exception as exc:
                c.execute("ROLLBACK TO request_write")
                results.append((False, exc))
            else:
                results.append((True, result))
            finally:
                c.execute("RELEASE request_write")
    return results


class WriteBatcher:
    def __init__(self, delay=.008, batch_size=64, max_pending=1024):
        self.queue = asyncio.Queue(maxsize=max_pending)
        self.delay = delay
        self.batch_size = batch_size
        self.closed = False
        self.task = asyncio.create_task(self.run())

    async def submit(self, operation):
        if self.closed:
            fail(503, "WRITE_UNAVAILABLE", "Write service is shutting down")
        future = asyncio.get_running_loop().create_future()
        try:
            self.queue.put_nowait((operation, future))
        except asyncio.QueueFull:
            fail(503, "WRITE_BUSY", "Write queue full; retry shortly")
        return await future

    async def run(self):
        stopping = False
        while not stopping:
            first = await self.queue.get()
            if first is None:
                break
            batch = [first]
            # A short collection window allows concurrent callers to share a
            # commit without delaying an isolated request significantly.
            await asyncio.sleep(self.delay)
            while len(batch) < self.batch_size:
                try:
                    item = self.queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if item is None:
                    stopping = True
                    break
                batch.append(item)
            try:
                results = await asyncio.to_thread(execute_batch, [op for op, _ in batch])
            except Exception as exc:
                # A transaction/commit failure invalidates every result.
                results = [(False, exc)] * len(batch)
            for (_, future), (ok, result) in zip(batch, results):
                if not future.done():
                    if ok:
                        future.set_result(result)
                    else:
                        future.set_exception(result)

    async def close(self):
        self.closed = True
        await self.queue.put(None)
        await self.task
