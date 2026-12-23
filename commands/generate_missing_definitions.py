from asyncio import run as aiorun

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
        for i in range(1, number + 1):
            generated_word = await pick_word_without_definition(lang)
            if not generated_word:
                typer.secho("No generated word without definition left.", fg="yellow")
                break
            try:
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
                typer.secho(str(e), fg="red")
            if i % 100 == 0:
                typer.secho(f"{i}/{number}: {created} created", fg="cyan")

        typer.secho(
            f"{created} definitions created, {duplicates} duplicates, {failures} failures.",
            fg="green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(generate_missing_definitions)
