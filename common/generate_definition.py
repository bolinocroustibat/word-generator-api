"""Generate fake definitions by altering real ones from the `real_definitions` table."""

from datetime import UTC, datetime

from tortoise.contrib.postgres.functions import Random
from tortoise.expressions import Q

from common.capitalize import decapitalize
from en.alter_text import alter_text_en
from fr.alter_text import alter_text_fr
from models import GeneratedDefinition, GeneratedWord, Language, RealDefinition

ALTER_TEXT = {"en": alter_text_en, "fr": alter_text_fr}
# Share of the words of a real definition replaced with generated words
DEFINITION_PERCENTAGES = {"en": 0.5, "fr": 0.6}
# Languages with gendered nouns and adjectives
GENDERED_LANGUAGES = ["fr"]

# The forms of generated words that can get a definition, as in word_filters.
# French real adjective definitions are all masculine.
DEFINABLE_WORDS = {
    "fr": (
        Q(type="noun", number="s", gender__in=["m", "f"])
        | Q(type="adjective", number="s", gender="m")
        | Q(type="verb", tense="infinitive")
        | Q(type="adverb")
    ),
    "en": (
        Q(type="noun", number="s")
        | Q(type="adjective")
        | Q(type="verb", tense="infinitive")
        | Q(type="adverb")
    ),
}


async def generate_definition(
    lang: str,
    percentage: float,
    ip: str | None = None,
    generated_word: GeneratedWord | None = None,
) -> dict:
    """
    Generate a definition by altering a real one, and save it in DB. Without a generated
    word, the real definition is picked first, then a generated word of the same type.
    With one, a real definition of the same type as the word is picked.
    """
    language = await Language.get(code=lang)

    if generated_word:
        real_definition = await get_random_real_definition(
            language=language, type=generated_word.type, gender=generated_word.gender
        )
    else:
        real_definition = await get_random_real_definition(language=language)
        generated_word = await pick_generated_word(
            language=language, type=real_definition.type, gender=real_definition.gender
        )
        if not generated_word:
            raise ValueError(f"No generated word found for type {real_definition.type}")

    text = real_definition.definition
    if lang == "fr":
        text = decapitalize(text)
    definition = await ALTER_TEXT[lang](
        text=text,
        percentage=percentage,
        forced_replacements={real_definition.string: generated_word.string},
    )

    await GeneratedDefinition.create(
        generated_word_id=generated_word.id,
        text=definition,
        date=datetime.now(UTC),
        ip=ip or "localhost",
    )

    return {
        "string": generated_word.string,
        "type": real_definition.type,
        "gender": real_definition.gender,
        "definition": definition,
    }


def word_filters(language: Language, type: str, gender: str | None) -> dict:
    """
    The filters of the generated words that can get a definition of the given type.
    """
    if type == "verb":
        return {"type": type, "tense": "infinitive"}
    if type == "adverb":
        # Adverbs have no number and no gender
        return {"type": type}
    filters: dict = {"type": type}
    if type == "noun" or language.code in GENDERED_LANGUAGES:
        # English adjectives have no number
        filters["number"] = "s"
    if language.code in GENDERED_LANGUAGES:
        filters["gender"] = gender
    return filters


async def pick_generated_word(
    language: Language, type: str, gender: str | None
) -> GeneratedWord | None:
    """
    Returns a random generated word of the given type, preferably one without a
    definition yet.
    """
    query = GeneratedWord.filter(language=language, **word_filters(language, type, gender))
    for candidates in [query.filter(generated_definitions__id__isnull=True), query]:
        word = await candidates.annotate(order=Random()).order_by("order").first()
        if word:
            return word
    return None


async def pick_word_without_definition(lang: str) -> GeneratedWord | None:
    """
    Returns a random generated word that can get a definition and has none yet.
    """
    language = await Language.get(code=lang)
    return (
        await GeneratedWord.filter(
            DEFINABLE_WORDS[lang], language=language, generated_definitions__id__isnull=True
        )
        .annotate(order=Random())
        .order_by("order")
        .first()
    )


async def get_random_real_definition(
    language: Language, type: str | None = None, gender: str | None = None
) -> RealDefinition:
    """
    Returns a random real definition, of the given type if any. The gender only applies
    to nouns and adjectives of gendered languages.
    """
    query = RealDefinition.filter(language=language)
    if type:
        query = query.filter(type=type)
        if language.code in GENDERED_LANGUAGES and type in ["noun", "adjective"]:
            query = query.filter(gender=gender)
    real_definition = await query.annotate(order=Random()).order_by("order").first()
    if not real_definition:
        raise RuntimeError(
            f"No {language.code} definitions of type {type} in DB:"
            f" run `python -m commands.import_wiktionary {language.code}`"
        )
    return real_definition
