"""
Put the capital back on the first letter of the French generated definitions. They were saved
lowercased, the first word being lowered for the tagging.

A definition is left as it is when the same word already has the capitalized version of it.
"""

import asyncio

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from common.db import prepare_db

CAPITALIZE_DEFINITIONS_FR = """
UPDATE generated_definitions AS d
SET text = upper(left(d.text, 1)) || substr(d.text, 2)
FROM generated_words AS w, languages AS l
WHERE d.generated_word_id = w.id
  AND w.language_id = l.id
  AND l.code = 'fr'
  AND left(d.text, 1) <> upper(left(d.text, 1))
  AND NOT EXISTS (
    SELECT 1 FROM generated_definitions AS other
    WHERE other.generated_word_id = d.generated_word_id
      AND other.text = upper(left(d.text, 1)) || substr(d.text, 2)
  )
"""


async def migrate():
    await prepare_db()
    try:
        async with in_transaction() as connection:
            updated, _ = await connection.execute_query(CAPITALIZE_DEFINITIONS_FR)
        print(f"{updated} French definitions capitalized.")
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(migrate())
