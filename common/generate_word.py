import json
import random
from datetime import UTC, datetime
from pathlib import Path

from tortoise.exceptions import IntegrityError

from common.real_word import if_real_exists
from en.classify import classify_en
from fr.classify import classify_fr
from models import GeneratedWord, Language

# Length bounds of a generated word, in characters
MIN_LENGTH = 3
MAX_LENGTH = 13
# Attempts to generate an acceptable word before giving up
ATTEMPTS = 11


# The languages whose generated words are classified and saved in DB
CLASSIFY = {"en": classify_en, "fr": classify_fr}
# The classes of a generated word given in the API responses, for each language
RESPONSE_FIELDS = {
    "en": ["type", "number", "tense"],
    "fr": ["type", "gender", "number", "tense", "conjug"],
}


def word_response(word: GeneratedWord, lang: str) -> dict:
    """The API response for a generated word: its string and classes."""
    return {"string": word.string} | {
        field: getattr(word, field) for field in RESPONSE_FIELDS[lang]
    }


async def generate_word_and_save(lang: str, ip: str) -> GeneratedWord | None:
    """
    Generate a word that was not generated yet, classify it and save it in DB. Returns
    None if no such word is found.
    """
    language = await Language.get(code=lang)

    for _ in range(10):
        string = await generate_word(lang=lang, must_not_be_real=True)
        if string is None:
            return None
        try:
            return await GeneratedWord.create(
                string=string,
                language=language,
                **CLASSIFY[lang](word=string),
                date=datetime.now(UTC),
                ip=ip,
            )
        except IntegrityError:
            print(f"Generated word '{string}' was already generated. Retrying...")
    return None


async def generate_word(lang: str, must_not_be_real: bool = True) -> str | None:
    """
    Generate a word of MIN_LENGTH to MAX_LENGTH characters that is not a real word
    (optional), by retrying the algorithm. Returns None if no attempt gives such a word.
    """
    json_proba_file = Path(f"{lang}/data/proba_table_2char_{lang.upper()}.json")

    for _ in range(ATTEMPTS):
        generated_word = _generate_word_core(json_proba_file)
        if MIN_LENGTH <= len(generated_word) <= MAX_LENGTH and not (
            must_not_be_real and await if_real_exists(lang=lang, string=generated_word)
        ):
            return generated_word
        print(f"Generated word '{generated_word}' not acceptable. Retrying...")

    return None


def _generate_word_core(json_proba_file: Path) -> str:
    """
    Generate a word that don't exist, based on the characters probability table,
    depending on each language.
    """
    with json_proba_file.open("r") as file:
        probas: dict = json.load(file)
    char1 = random.choices(
        list(probas["first_letter"].keys()),
        weights=list(probas["first_letter"].values()),
        k=1,
    )[0]
    word = char1
    # for _ in probas[char1]:
    # choose second char
    char2 = random.choices(list(probas[char1].keys()), weights=list(probas[char1].values()), k=1)[0]
    if char2 == "last_letter":
        # it's a 1-letter word
        return word
    # it's more than a 1-letter
    word = word + char2
    # now loop for other chars
    for i in range(0, 25):
        chosen_char = random.choices(
            list(probas[char1 + char2].keys()),
            weights=list(probas[char1 + char2].values()),
            k=1,
        )[0]
        if chosen_char == "last_letter":
            return word
        else:
            word = word + chosen_char
            char1 = char2
            char2 = chosen_char
    return word
