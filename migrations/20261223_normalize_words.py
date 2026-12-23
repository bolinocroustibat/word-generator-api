"""
Create the normalize_word() SQL function, which compares the words whatever their case, accents
and ligatures, and index the real words and the real definitions on it. To run before
python -m commands.clean_generated_words, which deletes the generated words that only differ
from a real word by their accents.
"""

import asyncio

from tortoise import Tortoise
from tortoise.transactions import in_transaction

from common.db import prepare_db

# unaccent is a trusted extension: the owner of the database can create it. The function names
# its dictionary to be immutable, as an index requires.
NORMALIZE_WORDS = """
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE OR REPLACE FUNCTION normalize_word(text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, lower($1)) $$;

CREATE INDEX IF NOT EXISTS real_words_normalized_idx
ON real_words (language_id, normalize_word(string));

CREATE INDEX IF NOT EXISTS real_definitions_normalized_idx
ON real_definitions (language_id, normalize_word(string));
"""


async def migrate():
    await prepare_db()
    try:
        async with in_transaction() as connection:
            await connection.execute_script(NORMALIZE_WORDS)
        print("Function normalize_word() and its indexes created (if they did not exist).")
    finally:
        await Tortoise.close_connections()


if __name__ == "__main__":
    asyncio.run(migrate())
