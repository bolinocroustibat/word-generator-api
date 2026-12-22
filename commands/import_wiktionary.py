"""Import word definitions from a Wiktionary dump into the `real_definitions` table.

The dumps are the Wiktionary extracts made by wiktextract, available on kaikki.org:
- French: https://kaikki.org/frwiktionary/rawdata.html (raw-wiktextract-data.jsonl.gz,
  about 700 MB), from the French Wiktionary
- English: https://kaikki.org/dictionary/English/ (kaikki.org-dictionary-English.jsonl.gz,
  about 530 MB), from the English Wiktionary
They are read line by line, without decompressing them to disk.

For each noun, verb, adjective and adverb, keeps the first usable sense of the first entry.
Leaves out proper nouns, compound words, inflected forms (plurals, feminines, participles...),
senses that only refer to another word, and French nouns without a single gender.

Wiktionary content is under the CC BY-SA 4.0 licence.
"""

import gzip
import json
import re
from asyncio import run as aiorun
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import typer
from tortoise import Tortoise
from tortoise.transactions import in_transaction

from common.db import prepare_db
from models import Language, RealDefinition

TYPES = {"noun": "noun", "verb": "verb", "adj": "adjective", "adv": "adverb"}
GENDERS = {"masculine": "m", "feminine": "f"}
# Senses that only refer to another word, or have no gloss
EXCLUDED_SENSE_TAGS = {"form-of", "alt-of", "no-gloss"}
MIN_LENGTH = 10
MAX_LENGTH = 300
BATCH_SIZE = 1000


@dataclass(frozen=True)
class Rules:
    # Only lowercase single words: leaves out proper nouns, compound words, abbreviations...
    word: re.Pattern
    # Glosses that only refer to another word
    referral: re.Pattern
    # Other unwanted glosses
    unwanted: re.Pattern | None = None
    # Leftover of labels at the start of a gloss
    label_leftover: re.Pattern | None = None
    gendered: bool = False
    # Glosses go from the most general to the most precise: take the first or the last
    last_gloss: bool = False


RULES = {
    "fr": Rules(
        word=re.compile(r"^[a-zàâäçéèêëîïôöùûüÿœæ]+$"),
        referral=re.compile(
            r"^(pluriel|féminin|masculin|participe|variante|ancienne orthographe|"
            r"forme|autre (?:orthographe|forme|graphie)|première|deuxième|troisième|"
            r"abréviation|sigle)\b",
            re.IGNORECASE,
        ),
        # Missing definitions, and demonyms ("Relatif à Lagord, commune française...")
        unwanted=re.compile(r"(?i:définition manquante)|^Relatifs? (?:à|au|aux) [A-ZÀ-Ý]"),
        # "(Vieilli) ou (Familier)"
        label_leftover=re.compile(r"^(?:ou|et|,)\s+(?=[A-ZÀ-Ý])"),
        gendered=True,
    ),
    "en": Rules(
        word=re.compile(r"^[a-z]+$"),
        # "Synonym of...", "simple past of...", "UK standard spelling of...", "Obsolete form of..."
        referral=re.compile(
            r"^(?:[\w'-]+ ){0,4}(?:spelling|plural|participle|past|(?:past|present) tense|singular|misspelling|"
            r"abbreviation|initialism|acronym|contraction|clipping|synonym) of\b"
            r"|^(?:alternative|archaic|obsolete|dated|nonstandard|dialectal|informal|shortened|"
            r"elongated|former) (?:form|name) of\b",
            re.IGNORECASE,
        ),
        last_gloss=True,
    ),
}


def read_entries(dump: Path, lang: str) -> Iterator[dict]:
    opener = gzip.open if dump.suffix == ".gz" else Path.open
    with opener(dump, "rt", encoding="utf-8") as f:
        for line in f:
            # Cheap filter before parsing: a dump can have hundreds of languages
            if f'"lang_code": "{lang}"' not in line:
                continue
            entry = json.loads(line)
            if entry.get("lang_code") == lang:
                yield entry


def get_gender(entry: dict, type: str, rules: Rules) -> str | None:
    if not rules.gendered or type == "verb" or type == "adverb":
        return None
    if type == "adjective":
        # Adjective entries are in the masculine form
        return "m"
    genders = {GENDERS[t] for t in entry.get("tags", []) if t in GENDERS}
    return genders.pop() if len(genders) == 1 else None


def get_definition(entry: dict, rules: Rules) -> str | None:
    """Returns the first usable gloss of an entry."""
    for sense in entry.get("senses", []):
        if "form_of" in sense or "alt_of" in sense:
            continue
        if EXCLUDED_SENSE_TAGS.intersection(sense.get("tags", [])):
            continue
        glosses = sense.get("glosses")
        if not glosses:
            continue
        gloss = " ".join(glosses[-1 if rules.last_gloss else 0].split())
        if rules.label_leftover:
            gloss = rules.label_leftover.sub("", gloss)
        if rules.referral.search(gloss):
            continue
        if rules.unwanted and rules.unwanted.search(gloss):
            continue
        if not MIN_LENGTH <= len(gloss) <= MAX_LENGTH:
            continue
        return gloss
    return None


def parse_dump(dump: Path, lang: str) -> Iterator[dict]:
    rules = RULES[lang]
    seen: set[tuple[str, str]] = set()
    for entry in read_entries(dump, lang):
        type = TYPES.get(entry.get("pos", ""))
        word = entry.get("word", "")
        if not type or not rules.word.match(word) or (word, type) in seen:
            continue
        if "form-of" in entry.get("tags", []):
            continue
        # Only the first entry of a word: usually its main meaning
        seen.add((word, type))
        gender = get_gender(entry, type, rules)
        if rules.gendered and type == "noun" and not gender:
            continue
        definition = get_definition(entry, rules)
        if definition:
            yield {"string": word, "type": type, "gender": gender, "definition": definition}


def import_wiktionary(
    lang: str = typer.Argument(..., help=f"Language: {', '.join(RULES)}"),
    dump: Path = typer.Argument(..., exists=True, dir_okay=False, help="Path to the dump"),
    dry_run: bool = typer.Option(False, help="Print counts and examples, save nothing"),
) -> None:
    """Replace the definitions of a language in DB with the ones from a Wiktionary dump."""
    if lang not in RULES:
        typer.secho(f"Invalid language: {lang}", fg="red")
        raise typer.Abort()

    async def _main():
        if dry_run:
            counts: dict[str, int] = {}
            for i, row in enumerate(parse_dump(dump, lang)):
                counts[row["type"]] = counts.get(row["type"], 0) + 1
                if i % 5000 == 0:
                    typer.echo(
                        f"{row['string']} ({row['type']}, {row['gender']}): {row['definition']}"
                    )
            typer.secho(f"{sum(counts.values())} definitions: {counts}", fg="green")
            return

        await prepare_db()
        try:
            language = await Language.get(code=lang)
            total = 0
            async with in_transaction():
                deleted = await RealDefinition.filter(language=language).delete()
                typer.secho(f"{deleted} old definitions deleted.", fg="yellow")
                batch: list[RealDefinition] = []
                for row in parse_dump(dump, lang):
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
    typer.run(import_wiktionary)
