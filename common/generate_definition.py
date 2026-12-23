"""Generate fake definitions by altering real ones from the `real_definitions` table."""

import random
import sys
from datetime import UTC, datetime

import sentry_sdk
from tortoise.contrib.postgres.functions import Random
from tortoise.exceptions import IntegrityError
from tortoise.expressions import Q
from tortoise.functions import Count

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

# Definitions of a generated word at most
MAX_DEFINITIONS = 5
# Share of the real words with 1, 2, 3, 4 and 5 or more senses, by type, as printed by
# `python -m commands.import_wiktionary <lang> <dump> --senses`
# on the dumps of December 2026
SENSE_SHARES: dict[str, dict[str, dict[int, float]]] = {
    "en": {
        "adjective": {1: 0.8821, 2: 0.0788, 3: 0.0211, 4: 0.0084, 5: 0.0097},
        "adverb": {1: 0.9196, 2: 0.0608, 3: 0.0117, 4: 0.0033, 5: 0.0046},
        "noun": {1: 0.8458, 2: 0.0892, 3: 0.0284, 4: 0.0131, 5: 0.0236},
        "verb": {1: 0.6812, 2: 0.1509, 3: 0.0627, 4: 0.0347, 5: 0.0705},
    },
    "fr": {
        "adjective": {1: 0.8040, 2: 0.1278, 3: 0.0382, 4: 0.0145, 5: 0.0155},
        "adverb": {1: 0.8389, 2: 0.1015, 3: 0.0350, 4: 0.0122, 5: 0.0124},
        "noun": {1: 0.7649, 2: 0.1316, 3: 0.0464, 4: 0.0215, 5: 0.0356},
        "verb": {1: 0.7404, 2: 0.1400, 3: 0.0511, 4: 0.0253, 5: 0.0431},
    },
}
# Weight of the words with several senses, compared with the real ones: a few more
MULTI_SENSE_BOOST = 1.1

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


def target_definitions(word: GeneratedWord, lang: str) -> int:
    """
    The number of definitions a generated word that can get some should have, from 1 to
    MAX_DEFINITIONS: drawn from the shares of the real words of its type with that many
    senses, a few more for several senses. The draw is seeded with the id of the word, so
    a word always gets the same number.
    """
    shares = SENSE_SHARES[lang].get(word.type or "")
    if not shares:
        return 1
    weights = [share * (MULTI_SENSE_BOOST if n > 1 else 1) for n, share in shares.items()]
    return random.Random(word.id).choices(list(shares), weights=weights)[0]


async def pick_generated_word(
    language: Language, type: str, gender: str | None
) -> GeneratedWord | None:
    """
    Returns a random generated word of the given type, preferably one without a
    definition yet, else one with fewer definitions than its target.
    """
    query = GeneratedWord.filter(language=language, **word_filters(language, type, gender))
    word = (
        await query.filter(generated_definitions__id__isnull=True)
        .annotate(order=Random())
        .order_by("order")
        .first()
    )
    if word:
        return word
    candidates = (
        await query.annotate(definitions=Count("generated_definitions"), order=Random())
        .filter(definitions__lt=MAX_DEFINITIONS)
        .order_by("order")
        .limit(100)
    )
    for word in candidates:
        if getattr(word, "definitions") < target_definitions(word, language.code):
            return word
    return None


async def words_missing_definitions(lang: str) -> list[tuple[GeneratedWord, int]]:
    """
    Returns the generated words that can get definitions and have fewer than their
    target, with the number of definitions they miss: first the words without any, then
    the others, each group in random order.
    """
    words = await (
        GeneratedWord.filter(DEFINABLE_WORDS[lang], language__code=lang)
        .annotate(definitions=Count("generated_definitions"))
        .filter(definitions__lt=MAX_DEFINITIONS)
    )
    missing = [
        (word, target_definitions(word, lang) - getattr(word, "definitions")) for word in words
    ]
    missing = [(word, n) for word, n in missing if n > 0]
    random.shuffle(missing)
    missing.sort(key=lambda item: getattr(item[0], "definitions") > 0)
    return missing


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
    Generate a word and save it in DB, with definitions if asked and if its form can get
    some: as many as target_definitions. Returns the API response for the word, with its
    definitions, or None if no word could be generated. A failed definition is reported to
    Sentry, and the word is still saved and returned.
    With defined, generate words until one gets a definition, and return None if none
    does in DEFINED_ATTEMPTS attempts. The other words are saved without definition.
    Raises DefinitionError after DEFINITION_ERRORS failed definitions.
    """
    errors = 0
    for _ in range(DEFINED_ATTEMPTS if defined else 1):
        response, error = await _generate_word_with_definition(lang, ip, definition or defined)
        if response and (response["definitions"] or not defined):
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
    Generate one word and save it in DB, with its definitions if asked and possible.
    Returns the API response for the word, or None, and the error of its first definition,
    if any.
    """
    generated_word = await generate_word_and_save(lang=lang, ip=ip)
    if not generated_word:
        return None, None
    response = word_response(generated_word, lang) | {"definitions": []}
    if not (
        definition
        and await GeneratedWord.filter(DEFINABLE_WORDS[lang], id=generated_word.id).exists()
    ):
        return response, None
    for _ in range(target_definitions(generated_word, lang)):
        try:
            generated = await generate_definition(
                lang=lang,
                percentage=DEFINITION_PERCENTAGES[lang],
                ip=ip,
                generated_word=generated_word,
            )
        except IntegrityError:
            # The same definition again: the word gets one fewer
            continue
        except Exception as e:
            # The word is saved anyway: report the error without failing
            sentry_sdk.capture_exception(e)
            print(f"No definition for '{generated_word.string}': {e!r}", file=sys.stderr)
            return response, None if response["definitions"] else e
        response["definitions"].append(generated["definition"])
    return response, None
