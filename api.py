import os
import tomllib
from pathlib import Path

import sentry_sdk
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from tortoise.contrib.fastapi import register_tortoise
from tortoise.contrib.postgres.functions import Random

from common import authenticate, generate_word_and_save
from common.db import get_database_url
from common.generate_definition import DEFINITION_PERCENTAGES
from common.generate_definition import generate_definition as generate_definition_for
from en import alter_text_en
from fr import alter_text_fr
from models import GeneratedDefinition, GeneratedWord, Language

load_dotenv()

# Load app name, version, commit variables from config file
# Need an absolute path for when we launch the scripts not from the project root dir (tweet command from cron, for example)
pyproject_filepath = Path(__file__).parent / "pyproject.toml"
with pyproject_filepath.open("rb") as f:
    config: dict = tomllib.load(f)
APP_NAME: str = config["project"]["name"]
DESCRIPTION: str = config["project"]["description"]
# Git tag, passed to the image by CI. The Sentry release created by CI has the same name.
VERSION: str = os.getenv("APP_VERSION", "dev")

ENVIRONMENT = os.getenv("ENVIRONMENT", "local")
SENTRY_DSN = os.getenv("SENTRY_DSN")
ALLOW_ORIGINS = os.getenv("ALLOW_ORIGINS", "http://localhost").split(",")
# Prefix under which the reverse proxy serves the API. Requests with or without it
# match the routes, so the API also works locally without a proxy.
ROOT_PATH = "/api"
# Longer texts take spaCy too long and block the worker
ALTER_TEXT_MAX_LENGTH = 2000
DEFINITION_LIST_MAX_COUNT = 50

if ENVIRONMENT not in ["local", "test"]:
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        release=VERSION,
        environment=ENVIRONMENT,
        # Set traces_sample_rate to 1.0 to capture 100%
        # of transactions for performance monitoring.
        # Sentry recommend adjusting this value in production,
        traces_sample_rate=1.0,
        # Sentry 3 collects personal data by default: collect no more than version 2 did
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "denylist", "terms": ["forwarded", "real-ip"]}},
            "database_query_data": False,
        },
    )


app = FastAPI(
    title=APP_NAME,
    description=DESCRIPTION,
    version=VERSION,
    root_path=ROOT_PATH,
    # The docs are served by the routes below, behind authentication
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

register_tortoise(
    app,
    db_url=get_database_url(),
    modules={"models": ["models"]},
)

limiter = Limiter(key_func=get_remote_address, enabled=ENVIRONMENT != "local")
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/{lang}/word/generate", tags=["word"])
@limiter.limit("20/minute")
async def generate_word(request: Request, lang: str) -> dict[str, str | None] | None:
    """
    Generate a random word and save it in DB.
    """
    if lang not in ["en", "fr", "it", "es"]:
        raise HTTPException(status_code=400, detail="Language not supported.")
    ip: str = request.client.host if request.client else "localhost"
    response: dict | None = await generate_word_and_save(lang=lang, ip=ip)
    if response:
        return response
    else:
        raise HTTPException(status_code=500, detail="Too many retries.")


@app.get("/{lang}/word/get", tags=["word"])
@limiter.limit("20/minute")
async def get_random_word_from_db(request: Request, lang: str) -> dict[str, str | None] | None:
    """
    Get a random generated word from DB.
    """
    if lang not in ["en", "fr"]:
        raise HTTPException(status_code=400, detail="Language not supported.")

    # Get language ID
    language = await Language.get(code=lang)

    word = (
        await GeneratedWord.filter(language=language)
        .annotate(order=Random())
        .order_by("order")
        .limit(1)
    )

    if not word:
        raise HTTPException(status_code=404, detail="No words found.")

    if lang == "en":
        return {
            "string": word[0].string,
            "type": word[0].type,
            "number": word[0].number,
            "tense": word[0].tense,
        }
    elif lang == "fr":
        return {
            "string": word[0].string,
            "type": word[0].type,
            "gender": word[0].gender,
            "number": word[0].number,
            "tense": word[0].tense,
            "conjug": word[0].conjug,
        }


@app.get("/{lang}/definition/generate", tags=["definition"])
@limiter.limit("3/minute")
async def generate_definition(request: Request, lang: str) -> dict[str, str | None]:
    """
    Generate a random fake/altered dictionnary definition.
    """
    if lang not in DEFINITION_PERCENTAGES:
        raise HTTPException(status_code=400, detail="Language not supported.")
    ip: str = request.client.host if request.client else "localhost"
    return await generate_definition_for(lang=lang, percentage=DEFINITION_PERCENTAGES[lang], ip=ip)


@app.get("/{lang}/definition/list", tags=["definition"])
@limiter.limit("20/minute")
async def list_random_definitions_from_db(
    request: Request,
    lang: str,
    count: int = Query(default=20, ge=1, le=DEFINITION_LIST_MAX_COUNT),
) -> list[dict[str, str | None]]:
    """
    Get a list of random generated definitions from DB, with their word.
    """
    if lang not in ["en", "fr"]:
        raise HTTPException(status_code=400, detail="Language not supported.")

    language = await Language.get(code=lang)

    definitions = (
        await GeneratedDefinition.filter(generated_word__language=language)
        .annotate(order=Random())
        .order_by("order")
        .limit(count)
        .prefetch_related("generated_word")
    )

    return [
        {
            "string": definition.generated_word.string,
            "type": definition.generated_word.type,
            "gender": definition.generated_word.gender,
            "definition": definition.text,
        }
        for definition in definitions
    ]


@app.get("/{lang}/alter", tags=["alter"])
@limiter.limit("6/minute")
async def alter_text(
    request: Request,
    lang: str,
    text: str = Query(max_length=ALTER_TEXT_MAX_LENGTH),
    percentage: float | None = 0.4,
) -> str:
    """
    Alter a text with random non existing words.
    """
    if lang == "en":
        return await alter_text_en(text, percentage or 0.4)
    elif lang == "fr":
        return await alter_text_fr(text, percentage or 0.4)
    else:
        raise HTTPException(status_code=400, detail="Language not supported.")


@app.get("/health", include_in_schema=False)
async def health():
    return {"status": "ok", "version": VERSION, "environment": ENVIRONMENT}


@app.get("/docs", include_in_schema=False)
async def get_swagger_documentation(username: str = Depends(authenticate)):
    return get_swagger_ui_html(openapi_url=f"{ROOT_PATH}/openapi.json", title="docs")


@app.get("/redoc", include_in_schema=False)
async def get_redoc_documentation(username: str = Depends(authenticate)):
    return get_redoc_html(openapi_url=f"{ROOT_PATH}/openapi.json", title="docs")


@app.get("/openapi.json", include_in_schema=False)
async def openapi(username: str = Depends(authenticate)):
    # The server URL makes Swagger's "Try it out" call the routes under the prefix
    return get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
        servers=[{"url": ROOT_PATH}],
    )


# In production nginx serves the frontend. Locally, serve it here so that the page and
# the API are on the same origin: http://localhost:8000 shows the page.
# Mounted last, so the routes above take precedence.
if ENVIRONMENT == "local":
    FRONTEND_DIR = Path(__file__).parent / "frontend"

    @app.get("/fr", include_in_schema=False)
    @app.get("/en", include_in_schema=False)
    async def frontend_page():
        return FileResponse(FRONTEND_DIR / "index.html")

    app.mount(
        "/",
        StaticFiles(directory=FRONTEND_DIR, html=True),
        name="frontend",
    )
