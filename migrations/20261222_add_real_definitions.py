"""
Create the real_definitions table. Then fill it with: python -m commands.import_wiktionary_fr
"""

import asyncio

from tortoise import Tortoise

from common.db import prepare_db


async def migrate():
    await prepare_db()
    try:
        # safe=True only creates the tables that do not exist yet
        await Tortoise.generate_schemas(safe=True)
        print("Table real_definitions created (if it did not exist).")
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(migrate())
