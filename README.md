# Shtab Notes

Install **Notes** from the Shtab catalog. The plugin runs inside FastAPI and
mounts a Web Component at `/plugins/notes`. It uses the core session, PostgreSQL
database and a separate Alembic history. Back up the database before upgrading.
Run `python -m shtab_notes.migrate upgrade head` after core migrations when
installing from source. Catalog installation applies migrations automatically.

Private notes belong to their author. Shared notes are visible to everyone.
Admins and trusted users can edit shared notes and move their private notes
to the shared root. Workspace revisions reject conflicting edits with HTTP 409.
Copy pending edits before reloading. Legacy browser notes and folders are
imported on first use.

Search, folders, pinned notes and Markdown preview are available in the web UI.
Raw HTML is shown as text. Links support HTTP, HTTPS and mailto.
MCP tools are `notes_list`, `notes_get` and `notes_create`.

For development use the [core workspace](https://github.com/shtab-project/core)
environment with this package installed. Set a disposable SHTAB_SECRET_KEY of
32 or more characters and run `python -m pytest tests` from this directory.
