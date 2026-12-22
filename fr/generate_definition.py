from datetime import UTC, datetime

from tortoise.contrib.postgres.functions import Random

from common import decapitalize
from models import GeneratedDefinition, GeneratedWord, Language, RealDefinition

from .alter_text import alter_text_fr


async def generate_definition_fr(percentage: float, ip: str | None = None) -> dict:
    random_definition = await get_random_definition_fr()
    real_string = random_definition["real_string"]
    type = random_definition["type"]
    gender = random_definition["gender"]
    definition = random_definition["definition"]

    # Get French language ID
    french = await Language.get(code="fr")

    if type == "verb":
        generated_word = (
            await GeneratedWord.filter(language=french, type=type, tense="infinitive")
            .annotate(order=Random())
            .order_by("order")
            .limit(1)
        )
    elif type == "noun":
        generated_word = (
            await GeneratedWord.filter(language=french, type=type, number="s", gender=gender)
            .annotate(order=Random())
            .order_by("order")
            .limit(1)
        )
    else:
        generated_word = (
            await GeneratedWord.filter(language=french, type=type, number="s", gender=gender)
            .annotate(order=Random())
            .order_by("order")
            .limit(1)
        )

    if not generated_word:
        raise ValueError(f"No generated word found for type {type}")

    generated_string: str = generated_word[0].string
    definition = await alter_text_fr(
        text=definition,
        percentage=percentage,
        forced_replacements={real_string: generated_string},
    )

    # Save definition in DB
    if not ip:
        ip = "localhost"
    await GeneratedDefinition.create(
        generated_word_id=generated_word[0].id,
        text=definition,
        date=datetime.now(UTC),
        ip=ip,
    )

    return {
        "string": generated_string,
        "type": type,
        "gender": gender,
        "definition": definition,
    }


async def get_random_definition_fr() -> dict:
    """
    Returns a random real word definition with its associated type and gender.
    """
    french = await Language.get(code="fr")
    real_definition = (
        await RealDefinition.filter(language=french)
        .annotate(order=Random())
        .order_by("order")
        .first()
    )
    if not real_definition:
        raise RuntimeError(
            "No French definitions in DB: run `python -m commands.import_wiktionary_fr`"
        )

    return {
        "real_string": real_definition.string,
        "type": real_definition.type,
        "gender": real_definition.gender,
        "definition": decapitalize(real_definition.definition),
    }
