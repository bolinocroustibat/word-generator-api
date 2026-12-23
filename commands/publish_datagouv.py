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
DATASET_DESCRIPTION = """\
Ce jeu de données rassemble {nb_words} mots qui n'existent pas en français mais qui en ont \
l'air, chacun avec une définition inventée elle aussi. Les mots respectent l'orthographe et les sonorités de la langue, \
et leurs définitions ont la forme de celles d'un vrai dictionnaire.

Ils ont été générés automatiquement. Un modèle statistique apprend, à partir d'une liste de \
vrais mots français, quelles suites de lettres sont probables, puis produit de nouveaux mots \
lettre par lettre. Les mots qui existent déjà sont écartés. Chaque mot est ensuite classé \
(nom, verbe, adjectif, adverbe) et, selon les cas, reçoit un genre, un nombre, un temps et \
une personne.

Chaque définition part de la vraie définition d'un mot de même catégorie, dont une partie \
des mots est remplacée par des mots inventés. Le résultat a la syntaxe d'une vraie \
définition, mais un sens absurde.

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
| `definition` | définition inventée |
"""


async def fetch_rows() -> list[dict[str, str]]:
    """
    Read the French words with a definition from the database, one row per word, with its
    first definition.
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
            "definition": definitions[word["id"]],
        }
        for word in words
        if word["id"] in definitions
    ]
    rows.sort(key=lambda row: row["mot"])
    return rows


def write_file(rows: list[dict[str, str]], output_file: Path) -> None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def publish(output_file: Path, nb_words: int, dataset_id: str | None) -> None:
    api_key = os.getenv("DATAGOUV_API_KEY")
    if not api_key:
        raise typer.BadParameter("DATAGOUV_API_KEY is not set in .env")

    client = Client(environment="www", api_key=api_key)
    payload = {
        "title": DATASET_TITLE,
        "description": DATASET_DESCRIPTION.format(nb_words=f"{nb_words:,}".replace(",", " ")),
        "license": "fr-lo",
        "frequency": "irregular",
        "tags": ["langue-francaise", "linguistique", "mots-inventes", "generation-de-texte"],
    }
    resource_payload = {"title": DATASET_TITLE}

    if dataset_id:
        dataset: Dataset = client.dataset(dataset_id)
        dataset.update(payload)
        # The uploaded CSV file, whatever its title, so a new title replaces the old one
        resources = [
            r
            for r in dataset.resources
            if getattr(r, "filetype", None) == "file" and getattr(r, "format", None) == "csv"
        ]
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
):
    """
    Publish the French generated words, with their generated definitions, on
    data.gouv.fr.

    Reads the `generated_words` and `generated_definitions` tables, keeps
    only the French words with a definition, leaves out personal data (IP
    addresses), ids and dates, writes one CSV file with one line per word
    and its first definition, then publishes it as a dataset.
    """
    rows = aiorun(fetch_rows())
    write_file(rows, OUTPUT_FILE)
    nb_words = len(rows)
    typer.secho(f"{OUTPUT_FILE}: {nb_words} words with a definition", fg="cyan")
    if dry_run:
        return
    try:
        publish(OUTPUT_FILE, nb_words, dataset_id)
    except (DatagouvAPIError, PermissionError) as e:
        typer.secho(f"data.gouv.fr error: {e}", fg="red", bold=True)
        raise typer.Exit(1) from e


if __name__ == "__main__":
    typer.run(main)
