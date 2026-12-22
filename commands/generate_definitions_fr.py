from asyncio import run as aiorun

import typer
from tortoise.exceptions import IntegrityError

from common import prepare_db
from fr.generate_definition import generate_definition_fr, pick_word_without_definition_fr


def generate_definitions_fr(number: int = 500) -> None:
    """
    Generate French definitions and save them in the DB, each one for an existing
    generated word that has no definition yet. Stops when no such word is left.
    """

    async def _main():
        await prepare_db()

        created = duplicates = failures = 0
        for i in range(1, number + 1):
            generated_word = await pick_word_without_definition_fr()
            if not generated_word:
                typer.secho("No generated word without definition left.", fg="yellow")
                break
            try:
                await generate_definition_fr(
                    percentage=0.6, ip="localhost", generated_word=generated_word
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
    typer.run(generate_definitions_fr)
