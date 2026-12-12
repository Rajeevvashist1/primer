Vendored, unmodified browser libraries (loaded offline by the app):

- marked 18.3.0 (MIT) - `marked.umd.js`, from the npm package `marked` (lib/marked.umd.js)
- mermaid 12.3.0 (MIT) - `mermaid.min.js`, from the npm package `mermaid` (dist/mermaid.min.js).
  12.3+ is required: lessons use its step-by-step flowchart animation (`e1@{ step: 1 }`).

To update: install the exact new version with npm, copy the file over, run tests/ui/ui.test.mjs and a real lesson.
Only use releases that are at least two weeks old.
