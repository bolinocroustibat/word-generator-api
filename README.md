# Word Generator API

This project replaces the former PHP version, [word-generator-php](https://github.com/bolinocroustibat/word-generator-php).

## Main dependencies

Python API with a PostgreSQL database, using FastAPI framework.

Core requirement:
- [Docker](https://www.docker.com/)
- [uv](https://docs.astral.sh/uv/) (for Python dependency management)

Main Python packages (managed by Docker):
- Python 3.11 to 3.14 (3.14 in Docker)
- [FastAPI](https://fastapi.tiangolo.com/) <1.0.0
- [Tortoise ORM](https://tortoise-orm.readthedocs.io/) >=0.19.3
- [Gunicorn](https://gunicorn.org/) >=23.0.0
- [uvicorn](https://www.uvicorn.org/) <1.0.0
- [NLTK](https://www.nltk.org/) <4.0
- [spaCy](https://spacy.io/) <4.0.0
- [spacy-lefff](https://pypi.org/project/spacy-lefff/) >=0.5.1

For the complete list of dependencies and their versions, see `pyproject.toml`.

## Endpoints

In production, the API is served under `https://word-generator.adriencarpentier.com/api`: prefix every path below with `/api`. Locally, the paths work with or without the prefix.

All endpoints use the `GET` method.

- `/docs` and `/redoc`:
  Display the documentation of the API, with the available endpoints and parameters, and a testing interface. They require the `API_USERNAME` and `API_PASSWORD` credentials (HTTP Basic).

The three `word` endpoints return words in the same format: the word (`string`), its classes (`type`, `number`, `tense`, and in French `gender` and `conjug`) and its fake definitions (`definitions`), a list from the oldest to the most recent, empty if it has none. Their parameter `defined` (`false` by default) restricts them to the words with a definition.

- `/{lang}/word/generate`:
  Generate a new word that doesn't exist. In English and French, store it in the DB, with definitions when its form can get some (singular noun, adjective, infinitive verb or adverb): one or more, see [Several definitions per word](#several-definitions-per-word). With `defined=true`, generate words until one gets a definition.
  Available `lang`: `en`, `fr`, `it`, `es` (only the word in Italian and Spanish, without `defined`)

- `/{lang}/word/get`:
  Get a random word from the DB of generated words, with its definitions.
  Available `lang`: `en`, `fr`

- `/{lang}/word/list`:
  Get a list of distinct random words from the DB of generated words, each one with its definitions.
  Available `lang`: `en`, `fr`
  Other parameters:
    - `count`: number of words, 20 by default, at most 50

- `/{lang}/alter`:
  Alter a text with random non existing words.
  Available `lang`: `en`, `fr`
  Other parameters:
    - `text`: at most 2000 characters
    - `percentage`: share of the words to replace, 0.4 by default

- `/health`:
  Status and version of the API.

## Frontend

`frontend/index.html` is a static page that shows random generated words with their definitions, sorted by letter. It calls `/api/{lang}/word/list?defined=true`, so it must be served on the same domain as the API. Its link previews (Open Graph and Twitter Card tags) point to `frontend/og-image.png`, at the production URL. With nginx, next to the `/api` location:

```nginx
location / {
    root /home/www/word-generator-api/frontend;
    try_files $uri /index.html;
}
```

The deploy updates the repository on the server, so the page is updated with each release.

Locally (`ENVIRONMENT=local`, the default), the API also serves the page: run `uv run uvicorn api:app --reload` and open http://localhost:8000. The page needs generated definitions in the local database.

## Running with Docker (recommended)

The easiest way to run the application is using Docker:

```bash
# Build and start all services
docker compose up --build

# Run in background
docker compose up -d

# Stop services
docker compose down

# View logs
docker compose logs -f
```

The API will be available at `http://localhost:8000`.

### Environment Configuration

1. Copy the example environment file:
```bash
cp .env.example .env
```

2. Update the `.env` file with your configuration values. See `.env.example` for all available options and their descriptions.

## Local Development Setup

If you prefer to run the application locally without Docker:

### Install Dependencies

Create a virtual environment and install the dependencies with [uv](https://docs.astral.sh/uv/):
```bash
uv sync
```

### Install French tagging data with Spacy

For the French language, you need to download the Spacy NLP data:
```bash
python3 -m spacy download fr_core_news_sm
```
or, with uv:
```bash
uv run python -m spacy download fr_core_news_sm
```

If any issue with the `fr_core_news_sm` model installing, one can install it manually with:
```bash
SITE_PACKAGES=$(uv run python -c "import sysconfig; print(sysconfig.get_path('purelib'))")
wget https://github.com/explosion/spacy-models/releases/download/fr_core_news_sm-3.8.0/fr_core_news_sm-3.8.0-py3-none-any.whl -P ./assets
unzip assets/fr_core_news_sm-3.8.0-py3-none-any.whl -d "$SITE_PACKAGES" && chmod -R 777 "$SITE_PACKAGES/fr_core_news_sm"
```

If any issue with pip in the venv for Spacy:
```bash
python3 -m ensurepip --default-pip
```

If Spacy lefff doesn't work, try to install it manually with pip and not with uv in the venv:
```bash
pip install spacy-lefff
```
or, with uv:
```bash
uv run pip install spacy-lefff
```

### Install English tagging data with NLTK

For the English language, you need to download the NLTK data used to tag the definitions:
```bash
uv run python -m nltk.downloader averaged_perceptron_tagger_eng punkt_tab
```

### Run the API

Launch the web server with:
```bash
uv run uvicorn api:app --reload
```

Inside the venv:
```bash
uvicorn api:app --reload
```

## Database Migrations

The project uses a simple migration system in the `migrations` directory. To run a migration:

```bash
# In Docker:
docker compose exec api uv run python -m migrations.YYYYMMDD_migration_name

# Locally:
uv run python -m migrations.YYYYMMDD_migration_name
```

## Lint and format the code

Before contributing to the repository, it is necessary to initialize the pre-commit hooks:
```bash
pre-commit install
```
Once this is done, code formatting and linting, as well as import sorting, will be automatically checked before each commit.

Lint and format with:
```bash
uv run ruff check --fix && uv run ruff format
```

## Commands

  - `build_proba_file.py` + language + optional `--chars-nb` (1 or 2, 2 by default): Create the probability file for the Markov chain. The word generation uses the 2-character files
  - `generate_words.py` + language + optional `--number`, `--no-definitions`, `--defined`: Generate a batch of words (500 by default) and save them in DB, with definitions for each word whose form can get some, unless `--no-definitions` is given. With `--defined`, generate until each of the `--number` words gets a definition
  - `generate_missing_definitions.py` + language + optional `--number`: Generate a batch of definitions (500 by default) for the generated words that have fewer than their target number of definitions, the words without any first, and save them in DB. With `--dry-run`, only count the missing definitions (see below)
  - `classify_generated_words.py` + language + optional `--dry-run`: Classify the generated words in DB again (type, gender, number, tense, conjugation), and save only the words whose classes change
  - `clean_generated_words.py` + language + optional `--dry-run`: Delete the generated words that are real words (in `real_words` or `real_definitions`, whatever their case, accents and ligatures) or out of the length bounds, with their definitions
  - `import_wiktionary.py` + language + path to the dump + optional `--dry-run`, `--senses`: Replace the real word definitions of a language in DB with the ones from a Wiktionary dump. With `--senses`, print instead the share of the real words with 1 to 5 or more senses by type (see below)
  - `publish_datagouv.py` + optional `--dry-run`, `--dataset-id`: Publish the French generated words with a definition on data.gouv.fr (see below)
  - `tweet.py` + language + optional: `--dry-run`: Generate a tweet and post it

Each command describes itself and its options with `--help`, for example `uv run python -m commands.generate_words --help`.

To run the commands, use for example:
```bash
# In Docker:
docker compose exec api uv run python -m commands.build_proba_file en

# Locally:
uv run python -m commands.build_proba_file en
```

## Import the real definitions

The generated definitions (`/{lang}/word/generate`) start from real word definitions stored in the `real_definitions` table. They come from the French and English Wiktionaries, as extracted by [wiktextract](https://github.com/tatuylonen/wiktextract) on [kaikki.org](https://kaikki.org/), under the CC BY-SA 4.0 licence.

```bash
# Create the table, once
uv run python -m migrations.20261222_add_real_definitions

# Download the dump (about 700 MB) and import it. Run again to update the definitions.
curl -O https://kaikki.org/frwiktionary/raw-wiktextract-data.jsonl.gz
uv run python -m commands.import_wiktionary fr raw-wiktextract-data.jsonl.gz
```

The same command imports the English definitions, from the English Wiktionary extract (about 530 MB):

```bash
curl -O https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl.gz
uv run python -m commands.import_wiktionary en kaikki.org-dictionary-English.jsonl.gz
```

## Several definitions per word

As in a real dictionary, a generated word can have several definitions, up to 5 (`MAX_DEFINITIONS`). Each word that can get definitions has a target number of them, drawn from the share of the real words of its type with 1, 2, 3, 4 and 5 or more senses in the Wiktionary (`SENSE_SHARES` in `common/generate_definition.py`), with a few more words with several senses (`MULTI_SENSE_BOOST`). The draw is seeded with the id of the word, so its target never changes.

The shares come from the dumps:

```bash
uv run python -m commands.import_wiktionary fr raw-wiktextract-data.jsonl.gz --senses
```

To generate the missing definitions in bulk, first for the words without any, then for the words below their target (until none is missing):

```bash
uv run python -m commands.generate_missing_definitions fr --dry-run
uv run python -m commands.generate_missing_definitions fr --number 5000
```

The words that got more than 5 definitions before the limit keep their 5 oldest ones after this migration:

```bash
uv run python -m migrations.20261223_limit_definitions
```

## Synchronize the databases

`scripts/sync_db.sh` replaces a database with a copy of the other one, between production and local. It runs on the development machine, reaches the server with ssh (an ssh host whose user can run `sudo docker` without a password) and uses the local `word-generator-db` container:

```bash
# Replace the local database with a copy of production
scripts/sync_db.sh pull <ssh-host>

# Replace the production database with a copy of the local one
scripts/sync_db.sh push <ssh-host>
```

Before replacing a database, the script saves it in `backups/` (ignored by git). `push` stops the API and cron containers during the restore, and asks for confirmation: everything created in production since the last `pull` is lost. With `--dry-run`, both make the dumps and show the counts of words and definitions, but change nothing.

## Publish the French words on data.gouv.fr

The command reads the French words and definitions from the database (no IP, id or date is published), only the words with a definition, one row per word with its first definition. Set `DATAGOUV_API_KEY` in `.env`, then:

```bash
# Only build export/mots-inventes-fr.csv
uv run python -m commands.publish_datagouv --dry-run

# Replace the file of the published dataset
uv run python -m commands.publish_datagouv --dataset-id 6b25895ca77bddb190842063

# Create a new dataset on www.data.gouv.fr
uv run python -m commands.publish_datagouv
```

## Usefuls resources

http://www.nurykabe.com/dump/text/lists/
