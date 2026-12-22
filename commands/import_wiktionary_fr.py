"""Import French word definitions from a Wiktionary dump into the `real_definitions` table.

The dump is the French Wiktionary extract made by wiktextract, available on kaikki.org:
https://kaikki.org/frwiktionary/rawdata.html (raw-wiktextract-data.jsonl.gz, about 700 MB).
It is read line by line, without decompressing it to disk.

For each French noun, verb, adjective and adverb, keeps the first usable sense of the first
entry. Leaves out proper nouns, compound words, inflected forms (plurals, feminines,
participles...) and nouns without a single gender.

Wiktionary content is under the CC BY-SA 4.0 licence.
"""

import gzip
import json
import re
from asyncio import run as aiorun
from collections.abc import Iterator
from pathlib import Path

import typer
from tortoise import Tortoise
from tortoise.transactions import in_transaction

from common.db import prepare_db
from models import Language, RealDefinition

LANGUAGE_CODE = "fr"
TYPES = {"noun": "noun", "verb": "verb", "adj": "adjective", "adv": "adverb"}
GENDERS = {"masculine": "m", "feminine": "f"}

# Only lowercase single words: leaves out proper nouns, compound words, abbreviations...
WORD_PATTERN = re.compile(r"^[a-zàâäçéèêëîïôöùûüÿœæ]+$")
# Senses that only refer to another word, or have no gloss
EXCLUDED_SENSE_TAGS = {"form-of", "alt-of", "no-gloss"}
# Glosses that only refer to another word
REFERRAL_PATTERN = re.compile(
    r"^(pluriel|féminin|masculin|participe|variante|ancienne orthographe|"
    r"forme|autre (?:orthographe|forme|graphie)|première|deuxième|troisième|abréviation|sigle)\b",
    re.IGNORECASE,
)
# Missing definitions, and demonyms ("Relatif à Lagord, commune française...")
UNWANTED_PATTERN = re.compile(r"(?i:définition manquante)|^Relatifs? (?:à|au|aux) [A-ZÀ-Ý]")
LABEL_LEFTOVER_PATTERN = re.compile(r"^(?:ou|et|,)\s+(?=[A-ZÀ-Ý])")
MIN_LENGTH = 10
MAX_LENGTH = 300
BATCH_SIZE = 1000


def read_entries(dump: Path) -> Iterator[dict]:
    opener = gzip.open if dump.suffix == ".gz" else Path.open
    with opener(dump, "rt", encoding="utf-8") as f:
        for line in f:
            # Cheap filter before parsing: the dump has hundreds of languages
            if '"lang_code": "fr"' not in line:
                continue
            entry = json.loads(line)
            if entry.get("lang_code") == LANGUAGE_CODE:
                yield entry


def get_gender(entry: dict, type: str) -> str | None:
    if type == "verb" or type == "adverb":
        return None
    if type == "adjective":
        # Adjective entries are in the masculine form
        return "m"
    genders = {GENDERS[t] for t in entry.get("tags", []) if t in GENDERS}
    return genders.pop() if len(genders) == 1 else None


def get_definition(entry: dict) -> str | None:
    """Returns the first usable gloss of an entry."""
    for sense in entry.get("senses", []):
        if "form_of" in sense or "alt_of" in sense:
            continue
        if EXCLUDED_SENSE_TAGS.intersection(sense.get("tags", [])):
            continue
        glosses = sense.get("glosses")
        if not glosses:
            continue
        gloss = " ".join(glosses[0].split())
        # Leftover of labels such as "(Vieilli) ou (Familier)"
        gloss = LABEL_LEFTOVER_PATTERN.sub("", gloss)
        if REFERRAL_PATTERN.match(gloss) or UNWANTED_PATTERN.search(gloss):
            continue
        if not MIN_LENGTH <= len(gloss) <= MAX_LENGTH:
            continue
        return gloss
    return None


def parse_dump(dump: Path) -> Iterator[dict]:
    seen: set[tuple[str, str]] = set()
    for entry in read_entries(dump):
        type = TYPES.get(entry.get("pos", ""))
        word = entry.get("word", "")
        if not type or not WORD_PATTERN.match(word) or (word, type) in seen:
            continue
        if "form-of" in entry.get("tags", []):
            continue
        # Only the first entry of a word: usually its main meaning
        seen.add((word, type))
        gender = get_gender(entry, type)
        if type == "noun" and not gender:
            continue
        definition = get_definition(entry)
        if definition:
            yield {"string": word, "type": type, "gender": gender, "definition": definition}


def import_wiktionary_fr(
    dump: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to the dump"),
    dry_run: bool = typer.Option(False, help="Print counts and examples, save nothing"),
) -> None:
    """Replace the French definitions in DB with the ones from a Wiktionary dump."""

    async def _main():
        if dry_run:
            counts: dict[str, int] = {}
            for i, row in enumerate(parse_dump(dump)):
                counts[row["type"]] = counts.get(row["type"], 0) + 1
                if i % 5000 == 0:
                    typer.echo(
                        f"{row['string']} ({row['type']}, {row['gender']}): {row['definition']}"
                    )
            typer.secho(f"{sum(counts.values())} definitions: {counts}", fg="green")
            return

        await prepare_db()
        try:
            language = await Language.get(code=LANGUAGE_CODE)
            total = 0
            async with in_transaction():
                deleted = await RealDefinition.filter(language=language).delete()
                typer.secho(f"{deleted} old definitions deleted.", fg="yellow")
                batch: list[RealDefinition] = []
                for row in parse_dump(dump):
                    batch.append(RealDefinition(language=language, **row))
                    if len(batch) >= BATCH_SIZE:
                        await RealDefinition.bulk_create(batch)
                        total += len(batch)
                        batch = []
                        typer.echo(f"{total} definitions saved...")
                if batch:
                    await RealDefinition.bulk_create(batch)
                    total += len(batch)
            typer.secho(f"{total} definitions saved in DB.", fg="green")
        finally:
            await Tortoise.close_connections()

    aiorun(_main())


if __name__ == "__main__":
    typer.run(import_wiktionary_fr)
