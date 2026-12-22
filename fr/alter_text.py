import math
import random

import spacy
from spacy.language import Language
from spacy.matcher import Matcher
from spacy.tokens import Doc, Token
from spacy_lefff import LefffLemmatizer, POSTagger
from tortoise.contrib.postgres.functions import Random

from common import capitalize, decapitalize
from models import GeneratedWord, RealWord
from models import Language as LanguageModel

from .correct_text import add_to_text_fr, correct_text_fr


# Better tagger than the default Spacy POS tagger
# See https://github.com/sammous/spacy-lefff
@Language.factory("french_lemmatizer")
def create_french_lemmatizer(nlp, name):
    return LefffLemmatizer(after_melt=True, default=True)


@Language.factory("melt_tagger")
def create_melt_tagger(nlp, name):
    return POSTagger()


_nlp = None


def _get_nlp():
    global _nlp
    if _nlp is None:
        _nlp = spacy.load("fr_core_news_sm", exclude=["ner"])
        _nlp.add_pipe("melt_tagger", after="parser")
        _nlp.add_pipe("french_lemmatizer", after="melt_tagger")
    return _nlp


Token.set_extension("replacement", default=None)
Token.set_extension("type", default=None)
Token.set_extension("number", default=None)
Token.set_extension("gender", default=None)
Token.set_extension("tense", default=None)
Token.set_extension("conjug", default=None)


POS_CORRESPONDANCE_FR = {
    # https://spacy.io/usage/linguistic-features
    "ADJ": {"type": "adjective"},
    # "ADP": {"type": "adposition"},
    "ADV": {"type": "adverb"},
    # "AUX": {"type": "auxiliary"},
    # "CCONJ": {"type": "coordinating conjunction"},
    # "DET": {"type": "determiner"},
    # "INTJ": {"type": "interjection"},
    "NOUN": {"type": "noun", "proper": False},
    # "NUM": {"type": "numeral"},
    # "PART": {"type": "particle"},
    # "PRON": {"type": "pronoun"},
    "PROPN": {"type": "noun", "proper": True},
    # "PUNCT": {"type": "punctuation"},
    # "SCONJ": {"type": "subordinating conjunction"},
    # "SYM": {"type": "symbol"},
    "VERB": {"type": "verb"},
    # "X": {"type": "other"},
}


async def alter_text_fr(
    text: str, percentage: float, forced_replacements: dict | None = None
) -> str:
    """
    Alter a text randomly using Spacy and Lefff
    """
    # The first word is lowered for the tagging: capitalized, it is often tagged as a proper
    # noun. The capital is put back on the altered text.
    starts_with_capital = text[:1].isupper()
    text = decapitalize(text)
    forced_replacements = forced_replacements or {}

    # Split into tokens/words
    doc: Doc = _get_nlp()(text)

    # Get French language ID
    french = await LanguageModel.get(code="fr")

    # Adjust the number of possible replacements
    replaceable_t_ids: list = get_replacable_tokens_ids(
        doc=doc, not_to_replace=list(forced_replacements.keys())
    )
    k: int = math.ceil(len(replaceable_t_ids) * percentage)
    # Pick the tokens to replace
    tokens_ids_to_replace: list = random.sample(replaceable_t_ids, k=k)
    # Add the replacements to the tokens
    doc = await replace_tokens(
        doc=doc,
        tokens_ids_to_replace=tokens_ids_to_replace,
        forced_replacements=forced_replacements,
        language=french,
    )

    # Build back the text from the tokens and their replacements
    altered_text = ""
    for t in doc:
        if t._.replacement:
            altered_text = add_to_text_fr(altered_text, t._.replacement)
        else:
            altered_text = add_to_text_fr(altered_text, t.text)

    altered_text = correct_text_fr(altered_text)
    return capitalize(altered_text) if starts_with_capital else altered_text


def get_replacable_tokens_ids(doc: Doc, not_to_replace: list[str]) -> list[int]:
    """
    Tag all the tokens that can be replaced
    """
    replaceable_t_ids = []
    for t in doc:
        if (
            t.pos_ in POS_CORRESPONDANCE_FR.keys()
            and len(t.text) > 1
            and t.text not in not_to_replace
            and t.text[-1] not in ["'", "’"]
            and t.text not in ["pas"]
        ):
            replaceable_t_ids.append(t.i)
    return replaceable_t_ids


async def replace_tokens(
    doc: Doc, tokens_ids_to_replace: list, forced_replacements: dict | None, language
) -> Doc:
    """
    Replace the tokens in the doc
    """
    forced_replacements = forced_replacements or {}
    for t in doc:
        if t.text in forced_replacements.keys():
            t._.replacement = forced_replacements[t.text]
            print("Force-replacing '{}' with '{}'...".format(t.text, t._.replacement))
        if t.i in tokens_ids_to_replace and not t._.replacement:
            # Tag the token by adding some extensions need for the DB select
            t = tag_token(t)
            if t.pos_ == "PROPN":
                replacement = (
                    await RealWord.filter(
                        language=language,
                        type="noun",
                        number=t._.number,
                        gender=t._.gender,
                        proper=True,
                    )
                    .annotate(order=Random())
                    .order_by("order")
                    .limit(1)
                )
            elif t.pos_ in ["NOUN", "ADJ", "VERB", "ADV"]:
                replacement = (
                    await GeneratedWord.filter(
                        language=language,
                        type=t._.type[0],  # This custom extension is set as a tuple...
                        # ...instead of a string. No idea why!
                        number=t._.number,
                        gender=t._.gender,
                        tense=t._.tense,
                        conjug=t._.conjug,
                    )
                    .annotate(order=Random())
                    .order_by("order")
                    .limit(1)
                )
            if replacement:
                if t.text.istitle():
                    t._.replacement = replacement[0].string.title()
                else:
                    t._.replacement = replacement[0].string
                print(
                    "Replacing '{}' ({} {} {}) with '{}'...".format(
                        t.text, t._.type[0], t._.gender, t._.number, t._.replacement
                    )
                )
                matcher = Matcher(_get_nlp().vocab)
                matcher.add("pattern1", [[{"LOWER": t.text}]])
                matches = matcher(doc)
                for _, pos, _ in matches:
                    doc[pos]._.replacement = t._.replacement
            else:
                print("Couldn't find any replacement for '{}'.".format(t.text))

    fix_elisions(doc)
    return doc


def tag_token(t: Token) -> Token:
    """ """
    t._.type = (POS_CORRESPONDANCE_FR[t.pos_]["type"],)
    if t.morph.get("Number", None):
        if t.morph.get("Number", None)[0] == "Sing":
            t._.number = "s"
        elif t.morph.get("Number", None)[0] == "Plur":
            t._.number = "p"
    if t.morph.get("Gender", None):
        if t.morph.get("Gender", None)[0] == "Masc":
            t._.gender = "m"
        elif t.morph.get("Gender", None)[0] == "Fem":
            t._.gender = "f"
    if t.morph.get("Person", None):
        t._.conjug = int(t.morph.get("Person", None)[0])
    if t.morph.get("VerbForm", None):
        if t.morph.get("VerbForm", None)[0] == "Inf":
            t._.tense = "infinitive"
        elif t.morph.get("VerbForm", None)[0] == "Part":
            if t.morph.get("Tense", None):
                if t.morph.get("Tense", None)[0] == "Past":
                    t._.tense = "past-participle"
        elif t.morph.get("VerbForm", None)[0] == "Fin":
            if t.morph.get("Tense", None):
                if t.morph.get("Tense", None)[0] == "Pres":
                    t._.tense = "present"
                elif t.morph.get("Tense", None)[0] == "Past":
                    t._.tense = "past"
                elif t.morph.get("Tense", None)[0] == "Fut":
                    t._.tense = "future"
    return t


# Full form of the elided words, "l'" aside: it depends on the gender
ELIDED_FULL_FORMS = {
    "d": "de",
    "s": "se",
    "j": "je",
    "m": "me",
    "t": "te",
    "n": "ne",
    "c": "ce",
    "qu": "que",
    "jusqu": "jusque",
    "lorsqu": "lorsque",
    "puisqu": "puisque",
}
# "h" counts as a vowel: we can't tell a silent "h" from an aspirated one
VOWELS = "aàâäeéèêëiîïoôöuùûüyÿœæh"


def fix_elisions(doc: Doc) -> None:
    """
    Give back its full form to an elided word followed by a replacement that starts
    with a consonant: "l'ancien" replaced with "l'torfure" becomes "la torfure".
    """
    for t in doc[1:]:
        previous = doc[t.i - 1]
        if (
            not t._.replacement
            or previous._.replacement
            or previous.text[-1] not in ["'", "’"]
            or t._.replacement[0].lower() in VOWELS
        ):
            continue
        elided = previous.text[:-1]
        if elided.lower() == "l":
            feminine = t._.gender == "f" or t.morph.get("Gender", None) == ["Fem"]
            full_form = "la" if feminine else "le"
        elif elided.lower() in ELIDED_FULL_FORMS:
            full_form = ELIDED_FULL_FORMS[elided.lower()]
        else:
            continue
        if elided[0].isupper():
            full_form = full_form.capitalize()
        print(f"Replacing '{previous.text}' with '{full_form}' before '{t._.replacement}'...")
        previous._.replacement = full_form
