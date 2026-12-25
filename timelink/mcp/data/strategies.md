# Query strategies — the canonical playbooks

The `strategies` topic of `timelink_guide`. Each playbook is a goal, the
exact tool calls that reach it, and what to check on the way. Follow
them instead of inventing a search: they encode what the data means
(`structure`, `linking`) and what the tools really return.

Shared conventions: every tool takes `database` (the name, `project/name`
or path from `list_databases`); tabular tools take `row_limit`/`offset`
and return `next_offset` while more rows exist; an empty page carries a
`note` that says what was checked and what to try next.

## 0. Orient before searching

1. `list_projects` — which projects exist, which have a database.
2. `list_databases` — the names to pass as `database`.
3. `db_info(database)` — row counts per table, the entity classes, and
   the `identity` block: how many real entities, by which users, and how
   many identity assertions are broken.
4. `db_schema(database)` — the Kleio group → class mapping; then
   `db_schema(database, "persons")` for the columns of one table.

Read `db_info` as a description of the data: many `persons` and few
`rentities` means most people are unresolved occurrences; a dynamic
class such as `carta` or `event` is a project-specific entity type you
can query like any other.

## 1. Check the vocabulary first

Vocabularies are data-dependent; a wrong value returns nothing without
an error.

1. `attribute_types(database)` — the `the_type` values that exist, with
   entity counts, distinct values and date ranges.
2. `attribute_values(database, the_type="residencia")` — the values of
   one type. Narrow with `groupname` or `dates_between=[from, to]`.

Only then filter on a value.

## 2. Search by attribute (the workhorse)

`find_entities_by_attribute(database, the_type=..., the_value=...)`

- `the_type` and `the_value`: a string is an SQL `LIKE` pattern (`%`
  any text, `_` one character: `"Coimbra%"`); a list is an exact
  IN-match.
- `entity_type`: default `person`; use a class from `db_schema` for
  anything else.
- `more_attributes=["residencia", "grau"]` joins further attributes as
  columns, so one row shows the person with several facts.
- `dates_in=[after, before]` bounds the attribute's date, exclusively, as
  a string comparison. It works for plain dates (`yyyymmdd`) and misses
  qualified ones — see "About dates" below.
- `name_like="%silva%"` filters by the entity's name at the same time.
- `show_elements=["name", "inside", "groupname", "the_source",
  "the_line"]` adds provenance columns to each row.

Page with `row_limit`/`offset`; collect the `id` values for the next
steps.

**About dates.** Dates are strings, normally `yyyymmdd` (`1712` and
`171203` for a year or a month). Kleio also writes qualifiers and ranges:
`>1755` after, `<1645` before, `>1755:<1758` between, and some projects
use dashed forms (`1527-07-10:1527-12-02`). In one research database
about four dates in ten are of that kind. `dates_in` compares strings, so
`[1700, 1800]` returns the plain dates of the century and drops
`>1755:<1758`. Before relying on a date filter, look at the values
(`attribute_values` shows the first and last date of a type); when
completeness matters, fetch without `dates_in` and filter the dates
yourself.

## 3. Search by name

`find_persons_by_name(database, name="matias carvalho", similar=True)`

Names are as written in the source. `similar=True` ignores particles
(`de`, `da`, `dos`...) and the order of name parts; with `similar=False`
use `LIKE` wildcards (`"%matias%"`). Expect several occurrences per
person; the result has `id`, `name`, `sex`, `obs`.

## 4. Build a profile

- `entity_details(database, ids=[...])` (at most 5) — the Kleio
  rendering: the entity with its attributes, its relations and, for an
  act, everything it contains. The richest single view.
- `entity_attributes(database, ids=[...], show_elements=[...])` — the
  same facts as a table, one row per attribute, for any number of ids;
  `include_attributes` / `exclude_attributes` filter the types.

For one person: `entity_details` first, then `entity_attributes` when
you need to count, sort or compare.

## 5. Relations between named entities

Kinship, professional, institutional and similar relations link two
persons, objects or geoentities.

- One entity: `entity_relations(database, id=..., direction="out|in|both",
  relation_type="parentesco%")` — each row names the other side with its
  id, name and class.
- A population: `find_relations(database, relation_type="parentesco",
  relation_value="pai", dates_in=[...], origin_name="%maria%")`.

Relation types are data-dependent (`parentesco`, `kinship`, `sociabilidade`
...): run `find_relations` once without a filter to sample them.

## 6. Participation in acts

Persons, places and other entities take part in acts (baptisms,
marriages, contracts, letters) with a role. This is stored as
`function-in-act` relations from the entity to the act, and **the
relation tools do not return them** (they only cover relations between
named entities — `structure` §3). Two tools do:

- The acts an entity takes part in: `entity_acts(database,
  id="b1685.1-per1-per2")` — one row per act with the role, in date
  order: `act_id`, `act_type`, `act_date`, `act_loc`, `act_ref`,
  `act_source`. Works for any class: a person, a place, a
  project-specific one.
- The entities in an act: `act_participants(database, id="b1685.1")` —
  the act itself (type, date, place, archival reference) and one row per
  participant with its role, in the order of the source. `role="pai"` or
  `role="geo%"` keeps some roles only.
- The act as transcribed, with everything it contains (relations,
  attributes, observations): `entity_details(database, ids=["b1685.1"])`.

Then `entity_attributes` or `entity_details` on the participants of
interest, and `entity_identity` to know which of them are the same
person.

## 7. Provenance: where does a fact come from

- `entity_source(database, ids=[...])` (up to 20) — for each entity the
  source it was extracted from (type, date, place, archival reference,
  Kleio file), its line, level and order in the transcription, and the
  nesting path of the source up to its root. Real entities and class
  definitions have no source; the result says so.
- `entity_details(database, ids=[<source id>])` for the source as
  transcribed.
- For problems in the file itself: `get_import_status(database)`,
  `get_import_report(database, file)` and `get_translation_report(database,
  file)`.

## 8. Counting people, not mentions

`persons` has one row per occurrence. A count of rows is a count of
mentions.

1. `db_info(database)["identity"]` — is anything identified, by whom?
2. `find_real_entities(database, user="...")` — the real entities of one
   user, with `n_occurrences`.
3. `entity_identity(database, ids=[...], user="...")` — the real entity
   behind each occurrence.

If `identity.real_entities` is 0 or the users are unknown to you, say
so in the answer: the count is of occurrences, not of people.

## 9. Identity and real entities

- One occurrence: `entity_identity(database, ids=["deh-joao-alberto-ref1"])`
  → `kind = occurrence`, its real entities per user, and its
  `identification` relations with `destination_exists`.
- One real entity: `entity_identity(database, ids=["rp718526"])` →
  `kind = real_entity`, its occurrences with name, class and source.
- A user's identifications: `find_real_entities(database, user="user",
  status="SOURCE", min_occurrences=2)`.

Read `linking` before interpreting statuses and users.

## 10. Updating a database from its sources

The pipeline is split so you stay in control; each step returns promptly.

1. `get_import_status(database)` — what is stale? Translation statuses:
   `T` needs translation, `P/Q` in progress/queued, `V` valid, `W`
   warnings, `E` errors. Import statuses: `N` new, or its last import
   did not complete, `U` needs reimport, `I` imported, `W`/`E` imported
   with warnings/errors.
2. `translate_sources(database)` — request translations (`force=True`
   for everything). Returns immediately.
3. `wait_for_translations(database)` — bounded wait (default 120 s).
   Re-invoke while `still_pending` is not empty; a second failure lands
   in `failed`.
4. `import_from_sources(database)` — import what is ready and new or
   updated; returns per-file stats and `skipped` files with reasons.
5. `get_import_status(database)` again — compare.
6. `get_translation_report(database, file)` and `get_import_report(database,
   file)` for anything with errors or warnings.

Without a `path`, the tools operate on the database's own project
sources. Writes other than this pipeline do not exist in this server.
Moving a legacy MHK home, identifications included, is the command
`timelink migrate mhk` (`linking` §6).

## 11. Reading a `note`

A `note` appears when a result is empty or when something needs saying:

- `no attribute type 'x' ... closest: ...` — a vocabulary miss; call
  `attribute_types`, then `attribute_values`.
- `type exists, no value matches ... values: ...` — a spelling or
  wildcard miss; check the values listed.
- `entity not found` / `N relations of this entity are not shown by this
  tool` — see §6 for the tools that cover acts, §4 for the entity.
- `takes part in no act` / `is a person, not an act` — the id was passed
  to the wrong one of the two act tools; the note names the right one.
- `no real entity ... users: ...` — pass a `user` that exists.

## 12. Beyond the tools: the Python package

An agent that can run Python has the whole `timelink` package; the tools
are thin wrappers over it.

```python
from timelink.api.database import TimelinkDatabase

# <dir> is the directory of the .sqlite file listed by list_databases
db = TimelinkDatabase("<name>", "sqlite", db_path="<dir>")
```

Opening a database this way re-creates its views and may create missing
tables — the MCP server does the same — but it does not change data.

What the tools expose:

- `timelink.pandas.attribute_types`, `attribute_values`,
  `entities_with_attribute`, `group_attributes`, `pname_to_df` — the
  functions behind the attribute and name tools, returning DataFrames
  without paging.
- `timelink.linking.service` — identity reads and writes (`linking` §8).

What only the package offers:

- `db.select(sql, as_dataframe=True)` — any read-only SQL, including
  direct queries on `relations`, `rentities` and `links`.
- `db.export_as_kleio(ids, filename)` — entities back to Kleio notation.
- `timelink.networks.network_from_attribute(attribute)` — a networkx
  graph of entities sharing an attribute value; `draw_network` renders
  it with Bokeh.
- `timelink.pandas.group_attributes`, `display_group_attributes` —
  attribute tables for a list of ids, with coloured display.
- `timelink.kleio` — the Kleio groups and the importer, to create or
  re-export sources.

Not in the package either: automatic record linking, an inference-rule
engine, Wikidata mapping. Do not look for them.
