# Timelink MCP server — start here

Timelink stores person-related information transcribed from historical
sources (parish registers, notarial deeds, biographical dictionaries)
and makes it searchable by attribute, name and relation.

## What the data means (read before your first search)

1. **A row in `persons` is a source occurrence, not a person.** The same
   historical person appears once per source, with a different id each
   time. Counting rows counts mentions. A resolved person is a *real
   entity* (`rentities`), reachable with `entity_identity`.
2. **Attributes are dated, sourced assertions** (`the_type`, `the_value`,
   `the_date`) and their vocabularies are data-dependent: the same notion
   is `naturalidade` in one database and `local-nascimento` in another.
   List the types, then the values, then search.
3. **Dates are strings**, usually `yyyymmdd`, sometimes with Kleio
   qualifiers and ranges (`>1755`, `<1645`, `>1755:<1758`).
   `dates_in=[after, before]` compares strings and silently misses the
   qualified ones; when completeness matters, search without it and read
   the dates.
4. **Classes and groups are per database.** `entities.class` picks the
   specialization table; `groupname` keeps the Kleio group the source
   used (many groups map to one class). Enumerate them with `db_schema`.
5. **Identity is per user and has a status.** Links carry `user`,
   `status` (`SOURCE` from the sources, `MANUAL` from the web UI) and
   `rule`.
6. **An empty result is information.** A wrong value returns no rows and
   no error; read the `note` in the result.

## Workflows

1. Orient: `list_projects` → `list_databases` → `db_info` → `db_schema`.
2. Search: `attribute_types` → `attribute_values` →
   `find_entities_by_attribute` (LIKE wildcards `%` and `_`; lists are
   exact IN-match) → `entity_attributes` / `entity_details` on the
   interesting ids; `find_persons_by_name` for names;
   `entity_relations` / `find_relations` for relations between people;
   `entity_acts` / `act_participants` for participation in acts;
   `entity_source` for where an entity comes from;
   `entity_identity` / `find_real_entities` for real entities.
3. Update: `get_import_status` → `translate_sources` →
   `wait_for_translations` (re-invoke while `still_pending`) →
   `import_from_sources` → `get_import_status`; read failures with
   `get_translation_report` / `get_import_report`.
4. Migrate a legacy MHK home: `scan_mhk_home` shows the plan; the
   migration is the command `timelink migrate mhk`, which imports the
   identification files, compares the result with the MHK database and
   offers to import what the files left behind (`linking` §6).

Tabular tools page with `row_limit`/`offset` and return `next_offset`
when more rows exist.

## Before designing a search, read the guide

`timelink_guide(topic=...)` returns the reference for each topic:

- `structure` — tables and views, ids, dates, wildcards, recipes.
- `linking` — occurrences vs real entities, identity relations, links,
  statuses and users; migrating identifications from MHK.
- `strategies` — the canonical query playbooks, tool call by tool call,
  and what the Python package offers beyond these tools.
