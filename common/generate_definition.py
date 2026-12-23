"""Generate fake definitions by altering real ones from the `real_definitions` table."""

import sys
from datetime import UTC, datetime

import sentry_sdk
from tortoise.contrib.postgres.functions import Random
from tortoise.expressions import Q

from common.generate_word import generate_word_and_save, word_response
from en.alter_text import alter_text_en
from fr.alter_text import alter_text_fr
from models import GeneratedDefinition, GeneratedWord, Language, RealDefinition

ALTER_TEXT = {"en": alter_text_en, "fr": alter_text_fr}
# Share of the words of a real definition replaced with generated words
DEFINITION_PERCENTAGES = {"en": 0.5, "fr": 0.6}
# Words generated at most to get one with a definition, when one is required
DEFINED_ATTEMPTS = 30
# Failed definitions after which the generation of a word with a definition stops, as the
# definitions are then probably all failing (missing NLTK or spaCy data...)
DEFINITION_ERRORS = 3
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

    definition = await ALTER_TEXT[lang](
        text=real_definition.definition,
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


class DefinitionError(Exception):
    """The definitions keep failing, so no word with a definition can be generated."""


async def generate_word_with_definition(
    lang: str, ip: str, definition: bool = True, defined: bool = False
) -> dict | None:
    """
    Generate a word and save it in DB, with a definition if asked and if its form can get
    one. Returns the API response for the word, with its definition or None, or None if no
    word could be generated. A failed definition is reported to Sentry, and the word is
    still saved and returned.
    With defined, generate words until one gets a definition, and return None if none
    does in DEFINED_ATTEMPTS attempts. The other words are saved without definition.
    Raises DefinitionError after DEFINITION_ERRORS failed definitions.
    """
    errors = 0
    for _ in range(DEFINED_ATTEMPTS if defined else 1):
        response, error = await _generate_word_with_definition(lang, ip, definition or defined)
        if response and (response["definition"] or not defined):
            return response
        if error:
            errors += 1
            if errors >= DEFINITION_ERRORS:
                raise DefinitionError(f"{errors} definitions failed, the last one with {error!r}")
    return None


async def _generate_word_with_definition(
    lang: str, ip: str, definition: bool
) -> tuple[dict | None, Exception | None]:
    """
    Generate one word and save it in DB, with a definition if asked and possible. Returns
    the API response for the word, or None, and the error of the definition, if any.
    """
    generated_word = await generate_word_and_save(lang=lang, ip=ip)
    if not generated_word:
        return None, None
    response = word_response(generated_word, lang) | {"definition": None}
    if (
        definition
        and await GeneratedWord.filter(DEFINABLE_WORDS[lang], id=generated_word.id).exists()
    ):
        try:
            generated = await generate_definition(
                lang=lang,
                percentage=DEFINITION_PERCENTAGES[lang],
                ip=ip,
                generated_word=generated_word,
            )
        except Exception as e:
            # The word is saved anyway: report the error without failing
            sentry_sdk.capture_exception(e)
            print(f"No definition for '{generated_word.string}': {e!r}", file=sys.stderr)
            return response, e
        response["definition"] = generated["definition"]
    return response, None
