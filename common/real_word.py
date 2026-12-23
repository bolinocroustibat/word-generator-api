import unicodedata
from pathlib import Path

from tortoise import Tortoise

from models import Language

# The ligatures that Unicode does not decompose, unfolded as the unaccent extension does
LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ß": "ss"})


def real_word_condition(string: str) -> str:
    """
    SQL condition true when the word given by the expression `string` is among the real words or
    the real definitions of the language $1, whatever its case, accents and ligatures (see
    normalize_word() in migrations/20261223_normalize_words.py). When $2 is true (English), a
    regular plural of a real noun counts as a real word.
    """
    return f"""EXISTS (
        SELECT 1 FROM real_words r
        WHERE r.language_id = $1 AND normalize_word(r.string) = normalize_word({string})
        UNION ALL
        SELECT 1 FROM real_definitions r
        WHERE r.language_id = $1 AND normalize_word(r.string) = normalize_word({string})
        UNION ALL
        SELECT 1 FROM real_words r
        WHERE $2 AND r.language_id = $1 AND r.type = 'noun' AND r.number = 's'
          AND right(normalize_word({string}), 1) = 's'
          AND normalize_word(r.string) = left(normalize_word({string}), -1)
    )"""


def normalize_word(string: str) -> str:
    """The word in lowercase, without its accents and ligatures, as normalize_word() in SQL."""
    decomposed = unicodedata.normalize("NFD", string.lower().translate(LIGATURES))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


async def if_real_exists(lang: str, string: str) -> bool:
    """
    Check if the word exists among the real words or the real definitions, whatever its
    case, accents and ligatures. In English, a regular plural of a real noun counts as a
    real word.
    """
    if lang in ["en", "fr"]:
        language = await Language.get(code=lang)
        rows = await Tortoise.get_connection("default").execute_query_dict(
            f"SELECT {real_word_condition('$3')} AS real", [language.id, lang == "en", string]
        )
        exists = rows[0]["real"]
    else:
        # For other languages, check against dictionary file
        normalized = normalize_word(string)
        with Path(f"{lang}/data/dictionary_{lang.upper()}.txt").open("r") as dictionary_file:
            exists = normalized in (normalize_word(word.strip()) for word in dictionary_file)
    if exists:
        print(f"Word '{string}' already exists in {lang} dictionary.")
    return exists
