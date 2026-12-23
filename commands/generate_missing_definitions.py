from asyncio import run as aiorun
from contextlib import redirect_stdout
from os import devnull
from pathlib import Path

import typer
from tortoise.exceptions import IntegrityError

from common import prepare_db
from common.generate_definition import (
    DEFINITION_PERCENTAGES,
    generate_definition,
    pick_word_without_definition,
)


def generate_missing_definitions(
    lang: str,
    number: int = typer.Option(500, help="Number of definitions to generate"),
) -> None:
    """
    Generate definitions and save them in DB, each one for an existing
    generated word whose form can get one and that has no definition yet.
    Stops when no such word is left.
    """
    if lang not in DEFINITION_PERCENTAGES:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        created = duplicates = failures = 0
        left = True
        # The messages of the generation functions would break the progress bar
        with (
            typer.progressbar(length=number, label="Generating definitions") as progress,
            Path(devnull).open("w") as quiet,
        ):
            for _ in range(number):
                generated_word = await pick_word_without_definition(lang)
                if not generated_word:
                    left = False
                    break
                try:
                    with redirect_stdout(quiet):
                        await generate_definition(
                            lang=lang,
                            percentage=DEFINITION_PERCENTAGES[lang],
                            ip="localhost",
                            generated_word=generated_word,
                        )
                    created += 1
                except IntegrityError:
                    duplicates += 1
                except ValueError as e:
                    failures += 1
                    typer.secho(str(e), fg="red", err=True)
                progress.update(1)
        if not left:
            typer.secho("No generated word without definition left.", fg="yellow")

        typer.secho(
            f"{created} definitions created, {duplicates} duplicates, {failures} failures.",
            fg="green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(generate_missing_definitions)
