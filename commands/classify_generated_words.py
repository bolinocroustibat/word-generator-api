from asyncio import run as aiorun

import typer

from common.db import prepare_db
from common.generate_word import CLASSIFY
from models import GeneratedDefinition, GeneratedWord


def classify(
    lang: str,
    dry_run: bool = typer.Option(False, help="List the changes, save nothing"),
) -> None:
    """
    Classify the generated words of a language in DB again: type, gender,
    number, tense and conjugation. Only the words whose classes change are
    saved. A changed word keeps its definitions, which may no longer match.
    """
    if lang not in CLASSIFY:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        await prepare_db()

        generated_words = await GeneratedWord.filter(language__code=lang)
        defined = set(
            await GeneratedDefinition.filter(generated_word__language__code=lang).values_list(
                "generated_word_id", flat=True
            )
        )

        changed = changed_defined = 0
        for word in generated_words:
            word_classes: dict = CLASSIFY[lang](word=word.string)
            changes = {
                field: (getattr(word, field), value)
                for field, value in word_classes.items()
                if getattr(word, field) != value
            }
            if not changes:
                continue
            changed += 1
            note = ""
            if word.id in defined:
                changed_defined += 1
                note = " (has definitions)"
            details = ", ".join(f"{field}: {old} -> {new}" for field, (old, new) in changes.items())
            typer.secho(f'"{word.string}": {details}{note}', fg="cyan")
            if not dry_run:
                await word.update_from_dict(word_classes).save(update_fields=list(changes))

        verb = "to update" if dry_run else "updated"
        typer.secho(
            f"{changed}/{len(generated_words)} generated words {verb},"
            f" {changed_defined} of them with definitions.",
            fg="yellow" if dry_run else "green",
        )

    aiorun(_main())


if __name__ == "__main__":
    typer.run(classify)
