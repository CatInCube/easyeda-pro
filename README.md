# easyeda-pro

Claude/Codex skill: read-only inspector and renderer for **EasyEDA Pro / JLCEDA Pro** projects,
format **V2** (`.epro`, `.eprj`) and **V3** (`.epro2`, `.eprj3`, `.eprj2`, `.epru`).

- `inspect`, `parts`, `nets`, `dump`, `render` (SVG, PNG via cairosvg / rsvg-convert / inkscape / ImageMagick)
- stdlib-only Python 3, no network access, never writes next to the input
- built from the official format docs (`easyeda/easyeda-file-format`); see `reference/formats.md` for sources, assumptions and known doc inconsistencies

## Install

Copy this repo to `~/.claude/skills/easyeda-pro` (or `~/.codex/skills/`). Or add the marketplace in `claude-plugin/`.

## Status

Tested only on synthetic samples built from the spec (`tests/`). Please try it on a real `.epro` and `.epro2` and note differences in the verified-facts log.
