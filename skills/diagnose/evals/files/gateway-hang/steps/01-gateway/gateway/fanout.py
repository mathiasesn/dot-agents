import asyncio


async def first(client, paths):
    """Ask for all paths at once, return the first answer and drop the rest."""
    tasks = [asyncio.create_task(client.fetch(path)) for path in paths]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        return done.pop().result()
    finally:
        for task in tasks:
            task.cancel()
