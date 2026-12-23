"""Read random generated words from DB, with their definitions."""

import random

from tortoise.contrib.postgres.functions import Random
from tortoise.expressions import Subquery

from common.generate_word import word_response
from models import GeneratedDefinition, GeneratedWord


async def get_random_words(lang: str, count: int, defined: bool = False) -> list[dict]:
    """
    Returns the API responses of distinct random generated words, each one with one of
    its definitions, picked at random, or None if it has none. With defined, only the
    words with a definition are picked.
    """
    query = GeneratedWord.filter(language__code=lang)
    if defined:
        query = query.filter(id__in=Subquery(GeneratedDefinition.all().values("generated_word_id")))
    words = await query.annotate(order=Random()).order_by("order").limit(count)

    definitions: dict[int, list[str]] = {}
    for word_id, text in await GeneratedDefinition.filter(
        generated_word_id__in=[word.id for word in words]
    ).values_list("generated_word_id", "text"):
        definitions.setdefault(word_id, []).append(text)

    return [
        word_response(word, lang)
        | {"definition": random.choice(definitions[word.id]) if word.id in definitions else None}
        for word in words
    ]
