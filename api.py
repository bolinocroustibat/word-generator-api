import os
import tomllib
from pathlib import Path

import sentry_sdk
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from tortoise.contrib.fastapi import register_tortoise

from common import authenticate, generate_word
from common.db import get_database_url
from common.generate_definition import DefinitionError, generate_word_with_definition
from common.random_word import get_random_words
from en import alter_text_en
from fr import alter_text_fr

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
WORD_LIST_MAX_COUNT = 50
# A word, its form and its definitions, as strings, None or a list of strings
WordResponse = dict[str, str | list[str] | None]
# The `defined` parameter of the word endpoints
DEFINED_QUERY = Query(default=False, description="Only the words with a definition")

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
async def generate_new_word(
    request: Request, lang: str, defined: bool = DEFINED_QUERY
) -> WordResponse:
    """
    Generate a random word. In English and French, save it in DB, with definitions when
    its form can get some: one or more, as many as the real words of its type often have.
    """
    if lang not in ["en", "fr", "it", "es"]:
        raise HTTPException(status_code=400, detail="Language not supported.")
    if defined and lang not in ["en", "fr"]:
        raise HTTPException(status_code=400, detail="No definitions in this language.")
    ip: str = request.client.host if request.client else "localhost"
    response: WordResponse | None
    if lang in ["en", "fr"]:
        try:
            response = await generate_word_with_definition(lang=lang, ip=ip, defined=defined)
        except DefinitionError as e:
            raise HTTPException(status_code=500, detail="Definitions are failing.") from e
    else:
        string = await generate_word(lang=lang)
        response = {"string": string} if string else None
    if not response:
        raise HTTPException(status_code=500, detail="Too many retries.")
    return response


@app.get("/{lang}/word/get", tags=["word"])
@limiter.limit("20/minute")
async def get_random_word_from_db(
    request: Request, lang: str, defined: bool = DEFINED_QUERY
) -> WordResponse:
    """
    Get a random generated word from DB, with its definitions, from the oldest to the most
    recent, or an empty list if it has none.
    """
    if lang not in ["en", "fr"]:
        raise HTTPException(status_code=400, detail="Language not supported.")
    words = await get_random_words(lang=lang, count=1, defined=defined)
    if not words:
        raise HTTPException(status_code=404, detail="No words found.")
    return words[0]


@app.get("/{lang}/word/list", tags=["word"])
@limiter.limit("20/minute")
async def list_random_words_from_db(
    request: Request,
    lang: str,
    count: int = Query(default=20, ge=1, le=WORD_LIST_MAX_COUNT),
    defined: bool = DEFINED_QUERY,
) -> list[WordResponse]:
    """
    Get a list of distinct random generated words from DB, each one with its definitions,
    from the oldest to the most recent, or an empty list if it has none.
    """
    if lang not in ["en", "fr"]:
        raise HTTPException(status_code=400, detail="Language not supported.")
    return await get_random_words(lang=lang, count=count, defined=defined)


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
