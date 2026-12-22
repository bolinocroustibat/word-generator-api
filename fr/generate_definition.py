from datetime import UTC, datetime

from tortoise.contrib.postgres.functions import Random
from tortoise.expressions import Q

from common import decapitalize
from models import GeneratedDefinition, GeneratedWord, Language, RealDefinition

from .alter_text import alter_text_fr


async def generate_definition_fr(
    percentage: float, ip: str | None = None, generated_word: GeneratedWord | None = None
) -> dict:
    """
    Generate a definition by altering a real one. Without a generated word, the real
    definition is picked first, then a generated word of the same type. With one, a
    real definition of the same type as the word is picked.
    """
    # Get French language ID
    french = await Language.get(code="fr")

    if generated_word:
        random_definition = await get_random_definition_fr(
            type=generated_word.type, gender=generated_word.gender
        )
    else:
        random_definition = await get_random_definition_fr()
        generated_word = await pick_generated_word_fr(
            language=french, type=random_definition["type"], gender=random_definition["gender"]
        )
        if not generated_word:
            raise ValueError(f"No generated word found for type {random_definition['type']}")

    real_string = random_definition["real_string"]
    type = random_definition["type"]
    gender = random_definition["gender"]
    definition = random_definition["definition"]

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


# The forms of generated words that can get a definition, as in pick_generated_word_fr.
# Real adjective definitions are all masculine.
DEFINABLE_WORDS = (
    Q(type="noun", number="s", gender__in=["m", "f"])
    | Q(type="adjective", number="s", gender="m")
    | Q(type="verb", tense="infinitive")
    | Q(type="adverb")
)


async def pick_word_without_definition_fr() -> GeneratedWord | None:
    """
    Returns a random generated word that can get a definition and has none yet.
    """
    french = await Language.get(code="fr")
    return (
        await GeneratedWord.filter(
            DEFINABLE_WORDS, language=french, generated_definitions__id__isnull=True
        )
        .annotate(order=Random())
        .order_by("order")
        .first()
    )


async def get_random_definition_fr(type: str | None = None, gender: str | None = None) -> dict:
    """
    Returns a random real word definition with its associated type and gender,
    of the given type if any. The gender only applies to nouns and adjectives.
    """
    french = await Language.get(code="fr")
    query = RealDefinition.filter(language=french)
    if type:
        query = query.filter(type=type)
        if type in ["noun", "adjective"]:
            query = query.filter(gender=gender)
    real_definition = await query.annotate(order=Random()).order_by("order").first()
    if not real_definition:
        raise RuntimeError(
            f"No French definitions of type {type} in DB:"
            " run `python -m commands.import_wiktionary fr`"
        )

    return {
        "real_string": real_definition.string,
        "type": real_definition.type,
        "gender": real_definition.gender,
        "definition": decapitalize(real_definition.definition),
    }
