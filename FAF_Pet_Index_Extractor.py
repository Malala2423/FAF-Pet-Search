#!/usr/bin/env python3
"""
Farm a Fish Pet Index Extractor

Reads the Pet Index from Fandom and converts its table
into structured JSON for the standalone Pet Search.

Supports:
- Live Fandom API retrieval
- Saved Fandom API JSON
- Saved wiki source
- Pet record validation
"""

import argparse
import datetime
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path


API_URL = "https://farm-a-fish.fandom.com/api.php"

FIELDS = [
    "name",
    "rarity",
    "event",
    "source",
    "type",
    "ability",
]


def retrieve_wiki_source():
    """Retrieve the latest Pet Index source from Fandom."""

    parameters = {
        "action": "query",
        "prop": "revisions",
        "titles": "Pet_Index",
        "rvprop": "ids|timestamp|content",
        "rvslots": "main",
        "format": "json",
        "formatversion": "2",
    }

    url = API_URL + "?" + urllib.parse.urlencode(parameters)

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "FAF-Pet-Search/1.0",
            "Accept": "application/json",
        },
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)

    return parse_api_response(data)


def parse_api_response(data):
    """Extract wiki source and revision information."""

    if "error" in data:
        raise ValueError(str(data["error"]))

    pages = data.get("query", {}).get("pages", [])

    if isinstance(pages, dict):
        pages = list(pages.values())

    if not pages:
        raise ValueError("No wiki pages returned.")

    page = pages[0]

    if "missing" in page:
        raise ValueError("Pet Index page not found.")

    revisions = page.get("revisions", [])

    if not revisions:
        raise ValueError("No revisions returned.")

    revision = revisions[0]

    source = (
        revision.get("slots", {})
        .get("main", {})
        .get("content")
    )

    if source is None:
        source = revision.get("*")

    if not isinstance(source, str) or not source:
        raise ValueError("Wiki source is missing.")

    metadata = {
        "revision_id": revision.get("revid"),
        "revision_timestamp": revision.get("timestamp"),
    }

    return source, metadata


def clean_cell(value):
    """Remove wiki formatting while preserving readable text."""

    value = re.sub(
        r"\[\[File:[^\]]+\]\]",
        "",
        value,
        flags=re.IGNORECASE,
    )

    value = re.sub(
        r"\[\[([^|\]]+)\|([^\]]+)\]\]",
        r"\2",
        value,
    )

    value = re.sub(
        r"\[\[([^\]]+)\]\]",
        r"\1",
        value,
    )

    value = re.sub(r"'{2,5}", "", value)

    value = re.sub(r"<[^>]+>", "", value)

    value = re.sub(r"\s+", " ", value)

    return value.strip()


def extract_pets(wikitext):
    """Extract pet records from the main Pet Index table."""

    match = re.search(
        r"(?m)^\{\|[^\n]*\bfaf-pet-index\b[^\n]*$",
        wikitext,
    )

    if not match:
        raise ValueError("Pet Index table not found.")

    table = wikitext[match.end():]

    end = re.search(r"(?m)^\|\}\s*$", table)

    if not end:
        raise ValueError("Pet Index table is incomplete.")

    table = table[:end.start()]

    pets = []
    cells = []

    def finish_row():
        nonlocal cells

        if not cells:
            return

        if len(cells) != 7:
            raise ValueError(
                f"Pet row has {len(cells)} columns; expected 7."
            )

        image, name, rarity, event, source, ability_type, ability = cells

        pet = {
            "name": clean_cell(name),
            "rarity": clean_cell(rarity),
            "event": clean_cell(event),
            "source": clean_cell(source),
            "type": clean_cell(ability_type),
            "ability": clean_cell(ability),
        }

        image_match = re.search(
            r"\[\[File:([^|\]]+)",
            image,
            flags=re.IGNORECASE,
        )

        if image_match:
            pet["image_file"] = image_match.group(1).strip()

        pets.append(pet)

        cells = []

    for line in table.splitlines():

        line = line.strip()

        if not line:
            continue

        if line.startswith("<!--"):
            continue

        if line.startswith("!"):
            continue

        if line.startswith("|-"):
            finish_row()
            continue

        if line.startswith("|"):

            cell = line[1:].strip()

            if cell.startswith("class="):
                if "|" not in cell:
                    raise ValueError("Malformed image cell.")
                cell = cell.split("|", 1)[1].strip()

            cells.append(cell)

    finish_row()

    return pets

def resolve_pet_images(pets):
    """
    Resolve original Fandom image URLs in batches.

    Preserves existing pet information and filenames.
    Missing images are reported rather than guessed.
    """

    filenames = sorted({
        pet["image_file"]
        for pet in pets
        if pet.get("image_file")
    })

    image_urls = {}
    batch_size = 25

    for start in range(0, len(filenames), batch_size):

        batch = filenames[start:start + batch_size]

        titles = [
            "File:" + filename.replace("_", " ")
            for filename in batch
        ]

        parameters = {
            "action": "query",
            "prop": "imageinfo",
            "iiprop": "url",
            "titles": "|".join(titles),
            "format": "json",
            "formatversion": "2",
        }

        url = API_URL + "?" + urllib.parse.urlencode(
            parameters
        )

        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "FAF-Pet-Search/1.0",
                "Accept": "application/json",
            },
        )

        with urllib.request.urlopen(
            request,
            timeout=30,
        ) as response:

            data = json.load(response)

        if "error" in data:
            raise ValueError(
                "Fandom image lookup failed: "
                + str(data["error"])
            )

        pages = data.get("query", {}).get("pages", [])

        if isinstance(pages, dict):
            pages = list(pages.values())

        for page in pages:

            info = page.get("imageinfo", [])

            if not info:
                continue

            image_url = info[0].get("url")

            if not image_url:
                continue

            title = page.get("title", "")

            if not title.lower().startswith("file:"):
                continue

            filename = title.split(":", 1)[1]

            key = filename.replace("_", " ").casefold()

            image_urls[key] = image_url

    missing = []

    for pet in pets:

        filename = pet.get("image_file", "")

        key = filename.replace("_", " ").casefold()

        image_url = image_urls.get(key)

        if image_url:
            pet["image_url"] = image_url
        else:
            missing.append(
                pet["name"] + ": " + filename
            )

    print(
        "Images resolved:",
        len(pets) - len(missing),
        "of",
        len(pets),
    )

    if missing:
        print("Missing images:")

        for item in missing:
            print(" -", item)

    return pets
def validate_pets(pets, minimum=147):
    """Check the extracted records before publishing."""

    if len(pets) < minimum:
        raise ValueError(
            f"Expected at least {minimum} pets, found {len(pets)}."
        )

    names = set()

    for pet in pets:

        for field in FIELDS:
            if not pet.get(field):
                raise ValueError(
                    f"Missing {field} for {pet.get('name', 'unknown pet')}"
                )

        name = pet["name"].casefold()

        if name in names:
            raise ValueError(
                f"Duplicate pet detected: {pet['name']}"
            )

        names.add(name)

    return True


def main():

    parser = argparse.ArgumentParser(
        description="Farm a Fish Pet Index Extractor"
    )

    source_group = parser.add_mutually_exclusive_group(
        required=True
    )

    source_group.add_argument(
        "--fetch",
        action="store_true",
        help="Retrieve live wiki source",
    )

    source_group.add_argument(
        "--api-json",
        help="Read a saved Fandom API JSON response",
    )

    source_group.add_argument(
        "--input",
        help="Read saved wiki source text",
    )

    parser.add_argument(
        "--output",
        default="pets.json",
    )

    parser.add_argument(
        "--min-count",
        type=int,
        default=147,
    )

    args = parser.parse_args()

    if args.fetch:

        source, metadata = retrieve_wiki_source()

    elif args.api_json:

        data = json.loads(
            Path(args.api_json).read_text(encoding="utf-8-sig")
        )

        source, metadata = parse_api_response(data)

        else:
        source = Path(args.input).read_text(
            encoding="utf-8"
        )

        metadata = {}

    pets = extract_pets(source)

    validate_pets(pets, args.min_count)

    pets = resolve_pet_images(pets)

    metadata["count"] = len(pets)
    metadata["extracted_at_utc"] = (
        datetime.datetime.now(
            datetime.timezone.utc
        ).isoformat()
    )

    output = {
        "metadata": metadata,
        "pets": pets,
    }

    output_path = Path(args.output)

    temporary_path = output_path.with_name(
        output_path.name + ".tmp"
    )

    temporary_path.write_text(
        json.dumps(
            output,
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    temporary_path.replace(output_path)

    print(f"SUCCESS: {len(pets)} pets extracted.")

    if metadata.get("revision_id"):
        print(
            "Wiki revision:",
            metadata["revision_id"],
        )

    print("Output:", output_path)


if __name__ == "__main__":
    main()
