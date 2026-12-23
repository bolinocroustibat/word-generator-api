from pathlib import Path

from models import Language, RealDefinition, RealWord


def _case_variants(string: str) -> list[str]:
    """The spellings of a word that a dictionary may use: lowercase, capitalized, uppercase."""
    return list({string.lower(), string.capitalize(), string.upper()})


async def if_real_exists(lang: str, string: str) -> bool:
    """
    Check if the word exists among the real words or the real definitions, whatever its
    case. In English, a regular plural of a real noun counts as a real word.
    """
    if lang in ["en", "fr"]:
        language = await Language.get(code=lang)
        variants = _case_variants(string)
        exists = (
            await RealWord.filter(language=language, string__in=variants).exists()
            or await RealDefinition.filter(language=language, string__in=variants).exists()
        )
        if not exists and lang == "en" and string.lower().endswith("s"):
            exists = await RealWord.filter(
                language=language, string__in=_case_variants(string[:-1]), type="noun", number="s"
            ).exists()
    else:
        # For other languages, check against dictionary file
        with Path(f"{lang}/data/dictionary_{lang.upper()}.txt").open("r") as dictionary_file:
            exists = string in (word.strip() for word in dictionary_file)
    if exists:
        print(f"Word '{string}' already exists in {lang} dictionary.")
    return exists
