"""Stage the static Pages artifact and check its bilingual navigation."""

import argparse
from html.parser import HTMLParser
from pathlib import Path
from shutil import copyfile
from urllib.parse import urlsplit


REPOSITORY = Path(__file__).resolve().parent.parent
PUBLIC_URL = "https://oalangomes.github.io/fetchcore/"
PAGES = {"index.html": "en", "pt-br/index.html": "pt-BR"}
FILES = {
    **{page: f"site/{page}" for page in PAGES},
    ".nojekyll": "site/.nojekyll",
    "styles.css": "site/styles.css",
    "site.js": "site/site.js",
    "assets/brand/mark.svg": "assets/brand/mark.svg",
    "assets/brand/mark-inverse.svg": "assets/brand/mark-inverse.svg",
    "social-preview.png": "assets/launch/github/social-preview.png",
}


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.language = None
        self.canonical = None
        self.alternates = {}
        self.social_image = None
        self.headings = 0
        self.ids = set()
        self.references = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "html":
            self.language = attrs.get("lang")
        if tag == "h1":
            self.headings += 1
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical = attrs["href"]
        if tag == "link" and attrs.get("rel") == "alternate":
            self.alternates[attrs["hreflang"]] = attrs["href"]
        if tag == "meta" and attrs.get("property") == "og:image":
            self.social_image = attrs["content"]
        if element_id := attrs.get("id"):
            if element_id in self.ids:
                raise ValueError(f"Duplicate id: {element_id}")
            self.ids.add(element_id)
        for attribute in ("href", "src"):
            if value := attrs.get(attribute):
                self.references.append(value)
        if target := attrs.get("data-copy"):
            self.references.append(f"#{target}")


def stage(destination):
    for target, source in FILES.items():
        source = REPOSITORY / source
        if target != ".nojekyll" and not source.stat().st_size:
            raise ValueError(f"Empty input: {source}")
        output = destination / target
        output.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, output)


def validate(destination):
    pages = {name: Page((destination / name).read_text(encoding="utf-8")) for name in PAGES}
    public_urls = {
        language: PUBLIC_URL + name.removesuffix("index.html") for name, language in PAGES.items()
    }
    for name, page in pages.items():
        language = PAGES[name]
        if page.language != language or page.headings != 1:
            raise ValueError(f"{name}: expected {language} and one main heading")
        if page.canonical != public_urls[language] or page.alternates != public_urls:
            raise ValueError(f"{name}: invalid canonical or language alternates")
        if page.social_image != f"{PUBLIC_URL}social-preview.png":
            raise ValueError(f"{name}: invalid social image URL")
        if page.ids != pages["index.html"].ids:
            raise ValueError(f"{name}: page anchors differ across languages")

        for reference in page.references:
            url = urlsplit(reference)
            if url.scheme or url.netloc:
                continue
            target = destination / name
            if url.path:
                target = (target.parent / url.path).resolve()
            if target.is_dir():
                target /= "index.html"
            if not target.is_relative_to(destination):
                raise ValueError(f"{name}: URL leaves Pages artifact: {reference}")
            relative = target.relative_to(destination).as_posix()
            if relative not in FILES or not target.is_file():
                raise ValueError(f"{name}: missing local target: {reference}")
            if url.fragment and relative in pages and url.fragment not in pages[relative].ids:
                raise ValueError(f"{name}: missing anchor: {reference}")

    print(f"Validated {len(pages)} locales and {len(FILES)} Pages files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the Pages artifact")
    destination = parser.parse_args().output.resolve()
    destination.mkdir(parents=True)
    stage(destination)
    validate(destination)
