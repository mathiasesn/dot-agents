# kiln

Builds a site: every file in `pages/` becomes a file in `out/`. An incremental build gives the same
`out/` as a clean build, only faster: pages that nothing has changed for are not rendered again.
A change to `site.json` may render every page again.

- `{{name}}` is a value from `site.json`
- `{{include x.html}}` inserts `parts/x.html`; `{{include? x.html}}` does too, if the file exists
- `{{links blog}}` lists the pages in `pages/blog` with their first line as the title

Run the tests with `python3 -m unittest discover`.
