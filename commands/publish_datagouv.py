import csv
import os
from asyncio import run as aiorun
from pathlib import Path

import typer
from datagouv import Client, DatagouvAPIError, Dataset
from dotenv import load_dotenv
from tortoise import Tortoise

from common.db import prepare_db
from models import GeneratedDefinition, GeneratedWord

load_dotenv()

LANGUAGE_CODE = "fr"
OUTPUT_FILE = Path(__file__).resolve().parent.parent / "export" / "mots-inventes-fr.csv"

COLUMNS = ["mot", "categorie", "genre", "nombre", "temps", "personne", "definition"]
CATEGORIES = {"noun": "nom", "verb": "verbe", "adjective": "adjectif", "adverb": "adverbe"}
TENSES = {
    "present": "present",
    "future": "futur",
    "past": "passe",
    "past-participle": "participe-passe",
    "infinitive": "infinitif",
}

DATASET_TITLE = "Mots inventés qui sonnent français, avec leurs définitions inventées"
RESOURCE_TITLE = "Mots inventés qui sonnent français"
DATASET_DESCRIPTION = """\
Ce jeu de données rassemble {nb_words} mots qui n'existent pas en français mais qui en ont \
l'air : ils respectent l'orthographe et les sonorités de la langue, et pourraient figurer \
dans un dictionnaire.

Ils ont été générés automatiquement. Un modèle statistique apprend, à partir d'une liste de \
vrais mots français, quelles suites de lettres sont probables, puis produit de nouveaux mots \
lettre par lettre. Les mots qui existent déjà sont écartés. Chaque mot est ensuite classé \
(nom, verbe, adjectif, adverbe) et, selon les cas, reçoit un genre, un nombre, un temps et \
une personne.

{definitions_intro} Elle part d'une vraie définition de dictionnaire dont certains mots \
sont remplacés par d'autres mots inventés, ce qui donne des définitions plausibles mais \
absurdes.

**Colonnes du fichier**

| colonne | description |
|---|---|
| `mot` | le mot inventé |
| `categorie` | `nom`, `verbe`, `adjectif` ou `adverbe` |
| `genre` | `m` (masculin) ou `f` (féminin), pour les noms et adjectifs |
| `nombre` | `s` (singulier) ou `p` (pluriel), pour les noms et adjectifs |
| `temps` | pour les verbes : `present`, `futur`, `passe`, `participe-passe` ou `infinitif` |
| `personne` | pour les verbes conjugués : 1 à 6 (1re personne du singulier à 3e personne du \
pluriel) |
| `definition` | {definition_column} |
"""
# The parts of the description that depend on whether only the words with a definition
# are published
DEFINITIONS_INTRO = {
    False: "{nb_definitions} de ces mots ont aussi une définition inventée.",
    True: "Chacun de ces mots a une définition inventée.",
}
DEFINITION_COLUMN = {
    False: "définition inventée, vide si le mot n'en a pas",
    True: "définition inventée",
}


async def fetch_rows(defined: bool = False) -> list[dict[str, str]]:
    """
    Read the French words and definitions from the database, one row per word. With
    defined, only the words with a definition.
    """
    await prepare_db()
    try:
        words = await GeneratedWord.filter(language__code=LANGUAGE_CODE).values(
            "id", "string", "type", "gender", "number", "tense", "conjug"
        )
        # From the most recent, so the first definition of each word overwrites the others
        definitions: dict[int, str] = {
            d["generated_word_id"]: d["text"]
            for d in await GeneratedDefinition.filter(generated_word__language__code=LANGUAGE_CODE)
            .order_by("-date", "-id")
            .values("generated_word_id", "text")
        }
    finally:
        await Tortoise.close_connections()

    rows = [
        {
            "mot": word["string"],
            "categorie": CATEGORIES.get(word["type"], word["type"] or ""),
            "genre": word["gender"] or "",
            "nombre": word["number"] or "",
            "temps": TENSES.get(word["tense"], word["tense"] or ""),
            "personne": word["conjug"] or "",
            "definition": definitions.get(word["id"], ""),
        }
        for word in words
        if word["id"] in definitions or not defined
    ]
    rows.sort(key=lambda row: row["mot"])
    return rows


def write_file(rows: list[dict[str, str]], output_file: Path) -> None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def publish(
    output_file: Path, nb_words: int, nb_definitions: int, dataset_id: str | None, defined: bool
) -> None:
    api_key = os.getenv("DATAGOUV_API_KEY")
    if not api_key:
        raise typer.BadParameter("DATAGOUV_API_KEY is not set in .env")

    client = Client(environment="www", api_key=api_key)
    payload = {
        "title": DATASET_TITLE,
        "description": DATASET_DESCRIPTION.format(
            nb_words=f"{nb_words:,}".replace(",", " "),
            definitions_intro=DEFINITIONS_INTRO[defined].format(
                nb_definitions=f"{nb_definitions:,}".replace(",", " ")
            ),
            definition_column=DEFINITION_COLUMN[defined],
        ),
        "license": "fr-lo",
        "frequency": "irregular",
        "tags": ["langue-francaise", "linguistique", "mots-inventes", "generation-de-texte"],
    }
    resource_payload = {"title": RESOURCE_TITLE}

    if dataset_id:
        dataset: Dataset = client.dataset(dataset_id)
        dataset.update(payload)
        resources = [r for r in dataset.resources if getattr(r, "title", None) == RESOURCE_TITLE]
        if resources:
            resources[0].update(resource_payload, file_to_upload=str(output_file), timeout=120)
        else:
            dataset.create_static(file_to_upload=str(output_file), payload=resource_payload)
    else:
        dataset = client.create_dataset(payload)
        dataset.create_static(file_to_upload=str(output_file), payload=resource_payload)

    typer.secho(f"Dataset published: {dataset.front_url} (id: {dataset.id})", fg="green")


def main(
    dry_run: bool = typer.Option(False, help="Only write the CSV file, publish nothing"),
    dataset_id: str | None = typer.Option(
        None, help="Update this existing dataset instead of creating a new one"
    ),
    defined: bool = typer.Option(False, help="Only publish the words with a definition"),
):
    """
    Publish the French generated words, with their generated definitions, on
    data.gouv.fr.

    Reads the `generated_words` and `generated_definitions` tables, keeps
    only French words, leaves out personal data (IP addresses), ids and
    dates, writes one CSV file with one line per word, then publishes it as
    a dataset. With --defined, only the words with a definition.
    """
    rows = aiorun(fetch_rows(defined))
    write_file(rows, OUTPUT_FILE)
    nb_words = len(rows)
    nb_definitions = sum(1 for row in rows if row["definition"])
    typer.secho(f"{OUTPUT_FILE}: {nb_words} words, {nb_definitions} with a definition", fg="cyan")
    if dry_run:
        return
    try:
        publish(OUTPUT_FILE, nb_words, nb_definitions, dataset_id, defined)
    except (DatagouvAPIError, PermissionError) as e:
        typer.secho(f"data.gouv.fr error: {e}", fg="red", bold=True)
        raise typer.Exit(1) from e


if __name__ == "__main__":
    typer.run(main)
