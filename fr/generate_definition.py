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

    generated_word = await pick_generated_word_fr(language=french, type=type, gender=gender)
    if not generated_word:
        raise ValueError(f"No generated word found for type {type}")

    generated_string: str = generated_word.string
    definition = await alter_text_fr(
        text=definition,
        percentage=percentage,
        forced_replacements={real_string: generated_string},
    )

    # Save definition in DB
    if not ip:
        ip = "localhost"
    await GeneratedDefinition.create(
        generated_word_id=generated_word.id,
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


async def pick_generated_word_fr(
    language: Language, type: str, gender: str | None
) -> GeneratedWord | None:
    """
    Returns a random generated word of the given type, preferably one without a
    definition yet.
    """
    if type == "verb":
        filters = {"type": type, "tense": "infinitive"}
    elif type == "adverb":
        # Adverbs have no number and no gender
        filters = {"type": type}
    else:
        filters = {"type": type, "number": "s", "gender": gender}

    query = GeneratedWord.filter(language=language, **filters)
    for candidates in [query.filter(generated_definitions__id__isnull=True), query]:
        word = await candidates.annotate(order=Random()).order_by("order").first()
        if word:
            return word
    return None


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
