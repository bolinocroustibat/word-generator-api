"""
Keep at most MAX_DEFINITIONS definitions per generated word: the oldest ones. Some words got
many more from the former /definition/generate endpoint and from the tweets.
"""

import asyncio

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from common.db import prepare_db
from common.generate_definition import MAX_DEFINITIONS

LIMIT_DEFINITIONS = """
DELETE FROM generated_definitions
WHERE id IN (
  SELECT id FROM (
    SELECT id, row_number() OVER (PARTITION BY generated_word_id ORDER BY date, id) AS rank
    FROM generated_definitions
  ) AS ranked
  WHERE rank > $1
)
"""


async def migrate():
    await prepare_db()
    try:
        async with in_transaction() as connection:
            deleted, _ = await connection.execute_query(LIMIT_DEFINITIONS, [MAX_DEFINITIONS])
        print(f"{deleted} definitions deleted, beyond {MAX_DEFINITIONS} per word.")
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(migrate())
