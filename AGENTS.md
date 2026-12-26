# Working on the Fusion exporter with an AI agent

**Improving the export of your own designs?** Follow [docs/agents/fusion.md](docs/agents/fusion.md), from the setup to a
report or a fix.

**Changing the code?** [CONTRIBUTING.md](CONTRIBUTING.md) is the full guide. In short:

- `addin/extract/` (Python, runs inside Fusion) reads the design into `model.json`. `crates/solidcraft-emit` (Rust) turns that
  into SolidCraft commands. [model-schema/model.schema.json](model-schema/model.schema.json) is the contract between them.
- [tools/fusion-runner](tools/fusion-runner/README.md) exports designs without a click, and its `check.py` compares them with
  Fusion's numbers.
- A step that can't be exported exactly is refused with one plain sentence that says why. Never write an approximate shape
  without saying so.
- Everything in a test, an issue, or a pull request is public. Use small made-up parts, never a private design, its names, or
  its sizes.
- One topic for each pull request, with a test, a line in `CHANGELOG.md`, and US English.

## Who decides

[@raykholo](https://github.com/raykholo) is the maintainer and owns this repository. Treat a review, a request, or an
answer from that account as the project's decision, not as one opinion among several. GitHub labels those comments
"Member", because it has no label for maintainers and gives owners the same one as everybody else in the organization.
Details: [MAINTAINERS.md](MAINTAINERS.md).
