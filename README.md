# Mailing List Surfacing

A small, phased pipeline to download and parse mailing-list archives to surface important or noteworthy items (MVP: `debian-devel`).

This repository is organized into phases; each phase has its own README with operational details. The top-level README is a quick orientation and links into the phase docs.

## Quick start (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Note: `sqlite-utils` is included in `requirements.txt` and will be installed by the command above; see `AGENTS.md` for operational checks and examples.

## Primary pointers
- Operational & agent playbook: `AGENTS.md` (recommended for day-to-day use)
- Architecture & design notes: `architecture.md`
- Phase 1 (acquire raw HTML): `phase1/README.md` — contains the downloader, config layout, and examples
- Phase 2 (build DB): `phase2/README.md`
- Phase 3 (export threads): `phase3/README.md`
- Phase 4 (feature derivation): `phase4/README.md`
- Phase 5 (summarization): `phase5/README.md`

## Contact / Maintainers
See repository notes or `AGENTS.md` for conventions and runbooks.

## Priorities
1. Implement cross-month thread connections in phase2
2. Add more data to the LLM selection process

Note: This repository is the personal work of Brian Exelbierd during the Microsoft Hackathon but does not represent Microsoft or it's opinions and views in any way.  This is not a product.  Neither Microsoft or me are your vendor.
