from asyncio import run as aiorun
from contextlib import redirect_stdout
from os import devnull
from pathlib import Path

import typer

from common import prepare_db
from common.generate_definition import (
    DEFINITION_PERCENTAGES,
    DefinitionError,
    generate_word_with_definition,
)
from models import GeneratedWord


def generate_words(
    lang: str,
    number: int = typer.Option(500, help="Number of words to generate"),
    definitions: bool = typer.Option(
        True, help="Also generate a definition for each word whose form can get one"
    ),
    defined: bool = typer.Option(
        False, help="Only count the words with a definition, generate until each gets one"
    ),
) -> None:
    """
    Generate words of a language, classify them and save them in DB, with
    a definition for each word whose form can get one, unless
    --no-definitions is given.

    With --defined, generate words until each of the --number words gets a
    definition. The other words generated meanwhile are saved without
    definition.
    """
    if lang not in DEFINITION_PERCENTAGES:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        words_before = await GeneratedWord.filter(language__code=lang).count()
        definitions_created = failures = 0
        # The messages of the generation functions would break the progress bar
        with (
            typer.progressbar(length=number, label="Generating words") as progress,
            Path(devnull).open("w") as quiet,
        ):
            for _ in range(number):
                try:
                    with redirect_stdout(quiet):
                        response = await generate_word_with_definition(
                            lang=lang, ip="localhost", definition=definitions, defined=defined
                        )
                except DefinitionError as e:
                    typer.secho(f"Stopped: {e}", fg="red", err=True)
                    break
                progress.update(1)
                if not response:
                    failures += 1
                    typer.secho("Too many retries.", fg="red", err=True)
                else:
                    definitions_created += len(response["definitions"])
        words = await GeneratedWord.filter(language__code=lang).count() - words_before
        typer.secho(
            f"{words} words and {definitions_created} definitions created, {failures} failures.",
            fg="green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(generate_words)
