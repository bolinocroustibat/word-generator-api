from asyncio import run as aiorun

import typer

from common import prepare_db
from common.generate_definition import DEFINITION_PERCENTAGES, generate_word_with_definition


def generate_words(
    lang: str,
    number: int = typer.Option(500, help="Number of words to generate"),
    definitions: bool = typer.Option(
        True, help="Also generate a definition for each word whose form can get one"
    ),
) -> None:
    """
    Generate words of a language, classify them and save them in DB, with
    a definition for each word whose form can get one, unless
    --no-definitions is given.
    """
    if lang not in DEFINITION_PERCENTAGES:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        words = defined = failures = 0
        for _ in range(number):
            response = await generate_word_with_definition(
                lang=lang, ip="localhost", definition=definitions
            )
            if not response:
                failures += 1
                typer.secho("Too many retries.", fg="red")
                continue
            words += 1
            if response["definition"]:
                defined += 1
            typer.secho(f"'{response['string']}' saved to the DB.", fg="cyan")
        typer.secho(
            f"{words} words and {defined} definitions created, {failures} failures.", fg="green"
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(generate_words)
