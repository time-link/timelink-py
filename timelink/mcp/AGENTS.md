# Timelink MCP server — guide for agents

How to use the Timelink MCP tools. **The reference itself lives in
`timelink/mcp/data/`** and is what the server sends to agents; this file
says where each piece is and how the server is put together.

| File in `timelink/mcp/data/` | Served as | Holds |
|---|---|---|
| `overview.md` | server `instructions` at connect; the default of `timelink_guide` | what the data means, the workflows, the topic index |
| `db-structure.md` | `timelink_guide(topic="structure")`; `timelink://schema/{database}` | conceptual model, tables, views, conventions, recipes |
| `linking.md` | `timelink_guide(topic="linking")` | occurrences vs real entities, identity relations, links, statuses, users, migrating identifications from MHK |
| `strategies.md` | `timelink_guide(topic="strategies")` | the canonical query playbooks; the Python package beyond the tools |

Every topic is also a static resource at `timelink://guide/<topic>`.
Edit the files there and nowhere else: a second copy of the model and
the conventions used to live in this file and drifted behind the
packaged one.

The tool set is specified in `docs/mcp-tools-draft.md` (26 tools, eight
groups). Tabular tools take `row_limit`/`offset` and return
`{rows, row_count, truncated, next_offset}` — page with `next_offset`
instead of asking for huge pages; the server caps pages at
`TIMELINK_MCP_MAX_ROWS` (default 500). A page with no rows carries
`note`, a string saying what was checked and what to try next.

## When to reach for each tool

| You want to… | Tool |
|---|---|
| See which projects exist (including ones with no database yet) | `list_projects` |
| Advise on migrating a legacy MHK home | `scan_mhk_home` (read-only; the migration itself is the `timelink migrate mhk` CLI — it imports the identification files, compares the result with the MHK database and offers to import what the files left behind: `linking.md` §6) |
| See which databases exist | `list_databases` → `db_info` → `db_schema` |
| Know how much of a database is identified | `db_info` → `identity`, and read its `note` |
| Know which attribute types exist | `attribute_types` — the first step of every attribute search |
| Know what an attribute type can be | `attribute_values` — **always before** filtering on values |
| Find entities by a property | `find_entities_by_attribute` (the workhorse) |
| Find a person by name | `find_persons_by_name` (`similar=true` strips de/da/dos/…) |
| The full profile of one entity, or a whole act as transcribed | `entity_details` (Kleio rendering, ≤5 ids); `entity_attributes` for a table |
| Relations of one entity, between named entities | `entity_relations`; population-level relation search → `find_relations` |
| The acts an entity takes part in, or the entities in an act | `entity_acts` / `act_participants` |
| Where an entity comes from | `entity_source` |
| Which real entity an occurrence belongs to, or the occurrences of a real entity | `entity_identity`; one user's real entities → `find_real_entities` |
| The reference for a topic | `timelink_guide(topic=...)` |
| Update the database from sources | `get_import_status` → `translate_sources` → `wait_for_translations` → `import_from_sources` → `get_import_status` |
| Understand a failed translation/import | `get_translation_report` / `get_import_report`; `kleio_server_info` if the server itself is the problem |

The **attribute-values-before-search pattern**: vocabularies are
data-dependent (`naturalidade` in one project is `local-nascimento` in
another). Call `attribute_types` to see which types exist, then
`attribute_values(the_type=...)` for the vocabulary, then filter — a
wrong value returns an empty page, not an error; its `note` names the
closest types or the frequent values.

**Registered projects anywhere on the machine.** Besides the
configured home, the server unions the machine registry
(`~/.timelink/projects.json`, managed with `timelink project add`) —
projects scattered anywhere on the disk appear in `list_projects` with
`source: registry` and their databases are reachable by their
registered `project/name`. The update pipeline only serves projects
under the configured home's Kleio server. Entries named `mhk-PROJECT`
are the folders of a legacy MHK home: `timelink migrate mhk` renames
them so when it migrates the project of that name, and the plain name
is then the migrated project (`linking.md` §6).

**Database names in multi-project homes.** `list_databases` searches the
whole timelink home recursively, so the same database name can exist in
several projects (each listing entry carries its `project` and `path`).
A bare name that matches several databases raises an error listing the
candidates — disambiguate with the qualified `project/name` form or a
path.

## The four facts agents get wrong

They are in the overview every agent receives; they matter most when
you change the tools.

1. **A `persons` row is a source occurrence, not a person.** The same
   historical person appears once per source with a different id each
   time. The resolved person is a real entity (`rentities`), tied to its
   occurrences by `links`, per user. Searches return occurrences;
   `entity_identity` and `find_real_entities` return people.
2. **`function-in-act` and `identification` are meta-relations.** The
   generic relation tools read the `nrelations` view, which joins both
   parties to `named_entities` (persons, objects, geoentities), so they
   return neither. Each has tools of its own, reading the tables
   directly because any class can take part in an act: participation in
   `tools/participation.py` (`entity_acts`, `act_participants`), identity
   in `tools/identity.py` (`entity_identity`, `find_real_entities`). Their
   empty results say so in a `note`; change `strategies.md` §6 and
   `hints.py` together.
3. **An `identification` destination is an occurrence id, never a rid.**
   The relation says "this occurrence is the same as that occurrence";
   the real entity is reached through `links`. A destination can be
   missing from the database (its source was never imported here), and
   then no link exists — `entity_identity` reports `destination_exists`.
4. **Dates are not always plain `yyyymmdd`.** Kleio qualifiers and ranges
   (`>1755`, `<1645`, `>1755:<1758`) are common in real databases and
   sort outside a `dates_in` string range, which then drops them
   silently. A date filter is a narrowing step, never a guarantee.

## The update workflow

The pipeline is split so you stay in control; each step returns promptly.
With no `path` argument the tools operate on the **database's own project
sources** (`projects/<project>/sources` in a multi-project home) — pass an
explicit path only to reach beyond it.

1. `get_import_status` — what is stale? Translation statuses:
   `T` needs translation, `P/Q` in progress/queued, `V` valid,
   `W` warnings, `E` errors. Import statuses: `N` new, `U` needs reimport,
   `I` imported, `W`/`E` imported with warnings/errors.
2. `translate_sources` — request translations of the stale files
   (`force=true` for everything). Returns immediately with the list.
3. `wait_for_translations` — bounded wait (default 120 s). Re-invoke while
   `still_pending` is non-empty. Failed translations are retried once
   automatically; a second failure lands in `failed`.
4. `import_from_sources` — import what is ready and new/updated. Returns
   per-file stats plus `skipped` files with reasons.
5. `get_import_status` again — compare before/after.
6. For any file with errors or warnings: `get_translation_report(file)`
   (Kleio server side) and `get_import_report(file)` (database side).
   `kleio_server_info` shows the server's url/version/health if updates
   misbehave (the token is never exposed).

## Layout of the package

- `server.py` — FastMCP assembly: `INSTRUCTIONS` is the overview topic;
   registers the tools and one static resource per guide topic.
- `guide.py` — `TOPICS`: topic name → packaged file and summary. A new
   topic is an entry here and a file in `data/`.
- `hints.py` — the `note` builders, run only when a result is empty.
- `paging.py`, `errors.py`, `databases.py`, `kleio.py`, `config.py` —
  paging, error surfacing, the connection cache, the Kleio server, the
  `TIMELINK_MCP_*` settings.
- `tools/` — one module per group; `register(mcp)` attaches plain
  functions wrapped in `tool_errors`, so the functions stay testable.
  `participation.py` and `provenance.py` read the `entities`,
  `relations`, `acts` and `sources` tables directly, so they depend on
  no view's idea of which classes are "named": a participant or an act
  can be a project-specific class.

When you add a tool: describe it in `docs/mcp-tools-draft.md`, add it to
`EXPECTED_TOOLS` in `tests/test_140_mcp_server.py`, and mention it in
the guide topic it belongs to — an agent only knows what a tool is for
if a description or the guide says so.

Deliberately absent: raw SQL `query` (use the curated tools), write
operations other than the import pipeline (the identity tools are
read-only; importing identifications from an MHK database belongs to the
`timelink migrate mhk` CLI), and network generation.
