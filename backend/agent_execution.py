"""Bounded fan-out for independent reads; stable output order and cancellation."""
import asyncio

async def parallel_reads(items,execute,limit=2):
    gate=asyncio.Semaphore(limit)
    async def worker(item):
        async with gate:return await execute(item)
    tasks=[asyncio.create_task(worker(item)) for item in items]
    try:return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        raise
