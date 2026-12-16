# FetchCore product website

English is at `/` within the Pages project. Brazilian Portuguese is at `/pt-br/`.
Edit both HTML pages when updating public copy. The stylesheet and the optional
checksum copy button are shared. Navigation and content work without JavaScript.

Preview the exact Pages artifact from the repository root with Python 3.11+
and Node.js:

```sh
preview_dir="$(mktemp -d)"
node --check site/site.js
python3 site/build.py "$preview_dir/fetchcore"
python3 -m http.server 8000 --bind 127.0.0.1 --directory "$preview_dir"
```

Open `http://127.0.0.1:8000/fetchcore/` or
`http://127.0.0.1:8000/fetchcore/pt-br/`. The build validates both pages,
their relative asset and anchor links, and their language alternates.

Set the GitHub Pages source to **GitHub Actions** before the first deployment.
Pull requests build and validate. A matching push to `master` or a manual run
on `master` deploys the validated artifact to the `github-pages` environment.

The demo excerpt comes from the [captured local SQLite run](../docs/guides/public-demo-v0.0.1.md#captured-sqlite-output-curated-source-slice).
Keep the fixture qualification and the link to the reproducible guide when
editing this excerpt.
