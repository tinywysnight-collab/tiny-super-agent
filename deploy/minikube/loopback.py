"""Trial-only loopback bridge. Never deployed to a real-provider workspace."""

import asyncio
from contextlib import suppress


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()


async def forward(reader, writer):
    with suppress(OSError):
        upstream, target = await asyncio.open_connection("qa-fixture", 8090)
        await asyncio.gather(pipe(reader, target), pipe(upstream, writer))


async def serve():
    async with await asyncio.start_server(forward, "127.0.0.1", 8090) as server:
        await server.serve_forever()


asyncio.run(serve())
