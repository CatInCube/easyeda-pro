# EasyEDA Pro reader skill

A read-only skill for inspecting EasyEDA Pro / JLCEDA Pro project containers and
their JSON-line documents. It can inventory records, dump them by type, list
component attributes, and render selected PCB or schematic records to SVG.

The project format is not fully documented. Field indexes in the default render
profile are guesses; use `inspect --detail` on the actual project and verify
renders before drawing conclusions. The parser does not modify project files or
compute schematic connectivity.

## Install

Copy this repository into a skill directory supported by your coding agent:

```sh
# Claude Code
mkdir -p ~/.claude/skills
cp -r easyeda-pro ~/.claude/skills/

# Codex (verify the supported skills path for your version)
mkdir -p ~/.codex/skills
cp -r easyeda-pro ~/.codex/skills/
```

In this repository, the skill entry point is `SKILL.md`. Run commands from the
repository root, for example:

```sh
python3 scripts/epro.py inspect project.epro
```

PNG conversion is optional and uses `cairosvg`, `rsvg-convert`, `inkscape`, or
ImageMagick when installed. Without one of these, SVG output is still produced.
No project-format dependency is required; the parser uses Python's standard
library.

See [`reference/formats.md`](reference/formats.md) for known format details and
fallback options.
