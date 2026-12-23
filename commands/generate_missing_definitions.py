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
    words_missing_definitions,
)


def generate_missing_definitions(
    lang: str,
    number: int = typer.Option(500, help="Number of definitions to generate at most"),
    dry_run: bool = typer.Option(False, help="Count the missing definitions, generate none"),
) -> None:
    """
    Generate definitions and save them in DB, for the existing generated
    words whose form can get some and that have fewer than their target
    number of definitions: first the words without any. Stops when no
    definition is missing.
    """
    if lang not in DEFINITION_PERCENTAGES:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        missing = await words_missing_definitions(lang)
        total = sum(n for _, n in missing)
        typer.secho(f"{len(missing)} words miss {total} definitions.", fg="cyan")
        if dry_run:
            return
        # One task per missing definition, the words without any first
        tasks = [word for word, n in missing for _ in range(n)][:number]

        created = duplicates = failures = 0
        # The messages of the generation functions would break the progress bar
        with (
            typer.progressbar(tasks, label="Generating definitions") as progress,
            Path(devnull).open("w") as quiet,
        ):
            for generated_word in progress:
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
        if len(tasks) == total:
            typer.secho("No missing definition left.", fg="yellow")

        typer.secho(
            f"{created} definitions created, {duplicates} duplicates, {failures} failures.",
            fg="green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(generate_missing_definitions)
