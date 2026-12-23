from asyncio import run as aiorun

import typer
from tqdm import tqdm

from common.db import prepare_db
from models import Language, RealWord


def delete_duplicate_real_words_fr() -> None:
    """
    Delete the duplicate French real words in DB, with the same string and
    type. Keeps the non-complex one, or else the oldest one, without a
    gender if theirs differ.
    """

    async def _main():
        await prepare_db()

        # Get French language ID
        french = await Language.get(code="fr")

        # Get all real words for French
        entries = await RealWord.filter(language=french)
        for e in tqdm(entries):
            similar_entries = await RealWord.filter(language=french, string=e.string, type=e.type)
            if len(similar_entries) > 1:
                for s in similar_entries:
                    if s.id != e.id:
                        if s.gender != e.gender:
                            s.gender = None
                            e.gender = None
                            await s.save(update_fields=["gender"])
                            await e.save(update_fields=["gender"])
                        if s.complex is True and e.complex is False:
                            print(f"1. Deleting {s.string} (id {s.id})\n")
                            await s.delete()
                        elif s.complex is False and e.complex is True:
                            print(f"2. Deleting {e.string} (id {e.id})\n")
                            await e.delete()
                            break
                        else:
                            if s.id > e.id:
                                print(f"3. Deleting {s.string} (id {s.id})\n")
                                await s.delete()
                            else:
                                print(f"4. Deleting {e.string} (id {e.id})\n")
                                await e.delete()
                                break

    aiorun(_main())


if __name__ == "__main__":
    typer.run(delete_duplicate_real_words_fr)
