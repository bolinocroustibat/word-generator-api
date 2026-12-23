from asyncio import run as aiorun

import typer
from tortoise import Tortoise

from common.db import prepare_db
from common.generate_word import MAX_LENGTH, MIN_LENGTH
from common.real_word import real_word_condition
from models import GeneratedWord, Language

# The generated words that would not pass the checks of generate_word: out of the length
# bounds, or real words whatever their case, accents and ligatures (see real_word_condition).
UNACCEPTABLE_WORDS = f"""
SELECT w.id, w.string,
       (SELECT COUNT(*) FROM generated_definitions d WHERE d.generated_word_id = w.id) AS definitions
FROM generated_words w
WHERE w.language_id = $1
  AND (length(w.string) NOT BETWEEN $3 AND $4 OR {real_word_condition("w.string")})
ORDER BY w.string
"""


def clean_generated_words(
    lang: str,
    dry_run: bool = typer.Option(False, help="List the words to delete, delete nothing"),
) -> None:
    """
    Delete the generated words that are real words, whatever their case,
    accents and ligatures, or out of the length bounds, with their
    definitions. Needs the migration 20261223_normalize_words.
    """
    if lang not in ["en", "fr"]:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        language = await Language.get(code=lang)
        words = await Tortoise.get_connection("default").execute_query_dict(
            UNACCEPTABLE_WORDS, [language.id, lang == "en", MIN_LENGTH, MAX_LENGTH]
        )
        for word in words:
            typer.secho(f'"{word["string"]}" ({word["definitions"]} definitions)', fg="cyan")

        definitions = sum(word["definitions"] for word in words)
        total = await GeneratedWord.filter(language=language).count()
        if dry_run:
            typer.secho(
                f"{len(words)}/{total} generated words and {definitions} definitions to delete.",
                fg="yellow",
            )
            return
        # The definitions are deleted by the cascade of the foreign key
        await GeneratedWord.filter(id__in=[word["id"] for word in words]).delete()
        typer.secho(
            f"{len(words)}/{total} generated words and {definitions} definitions deleted.",
            fg="green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(clean_generated_words)
