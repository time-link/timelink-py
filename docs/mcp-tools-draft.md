# Timelink MCP server — proposed tool call set (draft)

Status: **validated** (open questions resolved 2026-10-03, see §6). Every
tool below is mapped to the exact
`timelink-py` library call it would wrap, so it can be checked against the
package code and the tutorial notebooks
(`tests/timelink-home/projects/tutorial/notebooks/02-tutorial.ipynb`).

Target users: AI agents that need to (1) discover Timelink databases,
(2) search them by attributes and relations, (3) explore the relations of
specific entities, and (4) update databases from Kleio source files.

---

## 1. Server model

The MCP server is a long-running Python process holding state that agents
should not have to manage:

* **Database connections.** A cache of `TimelinkDatabase` instances keyed by
  `(db_type, db_name)`. Tools take a `database` name parameter; the server
  resolves it (from the list returned by `list_databases`) and connects on
  first use. Connections are reused across calls.
* **Kleio server.** One Kleio server per server process, started lazily
  (only by the source-update tools): `KleioServer.start(kleio_home=...)` or
  `KleioServer.attach(url, token)` when a server is already running.
  Query-only calls never touch Docker.
* **Credentials.** Postgres password and Kleio token come from environment
  variables / keychain helpers; they are **never** included in tool output
  (mirrors `TimelinkNotebook.print_info(show_token=False)`).

### Environment configuration

Five variables; `TIMELINK_MCP_HOME` alone covers a standard deployment.

| Variable | Purpose | Default |
|---|---|---|
| `TIMELINK_MCP_HOME` | the timelink/kleio home: root searched recursively for `*.sqlite` databases **and** home of a locally started Kleio server | `~/.timelink` |
| `TIMELINK_MCP_SQLITE_ROOT` | override the database search root — only when databases live outside the home, or to narrow scope to one directory | `TIMELINK_MCP_HOME` |
| `TIMELINK_MCP_REGISTRY` | the machine project registry (§6.8) | `~/.timelink/projects.json` |
| `TIMELINK_MCP_DB_TYPE` | `sqlite` or `postgres` | `sqlite` |
| `TIMELINK_MCP_KLEIO_URL` + `TIMELINK_MCP_KLEIO_TOKEN` | attach to a running Kleio server instead of starting one | none |
| `TIMELINK_MCP_MAX_ROWS` | hard cap on rows returned per page by any tool | `500` |

One home root covers every documented timelink-home layout: single
project (`<home>/database/sqlite`), multi-project
(`projects/<project>/database/sqlite` plus `system`), project with
git-submodule subprojects and legacy MHK (`sources/<project>/database`)
— the root is walked recursively, so all projects' databases are
discovered from it.

## 2. Conventions shared by all tools

* `database` (string, required except on `list_databases`): database name as
  shown by `list_databases`. In a multi-project home the same name can
  exist in several projects; then use the qualified `project/name` form
  (or a path, absolute or relative to the search root). A bare name that
  matches several databases raises an error listing the candidates.
* **Row limits and paging.** Every tabular tool takes `row_limit`
  (default 30) and `offset` (default 0), and returns
  `{rows: [...], row_count, truncated, next_offset}` — `next_offset` is
  present when more rows exist, so the agent can either page through a
  large result or refine the search. The server enforces
  `TIMELINK_MCP_MAX_ROWS` (500 by default) as the per-page hard cap; the
  cap is a deployment setting, raised via the environment variable when a
  use case needs bigger pages.
* **Dates** are Timelink date strings compared lexically: `yyyy`,
  `yyyymm` or `yyyymmdd` (e.g. `dates_in=["1535","1600"]`, as used in the
  tutorial notebook for `attribute_values`). Kleio qualifiers and ranges
  (`>1755`, `<1645`, `>1755:<1758`) are strings too and sort outside a
  plain range: a `dates_in` filter drops them silently (see the
  `structure` topic).
* **Wildcards.** String filters passed to the library use SQL `LIKE`
  semantics (`%` any string, `_` one char). Lists mean exact IN-match.
  `entities_with_attribute` applies `LIKE` when `the_type`/`the_value` is a
  string and `IN` when it is a list — the tool exposes both via
  `string | string[]`.
* **Entity ids** are the alphanumeric ids used in the database (e.g.
  `140338` in the tutorial) and in Kleio files.
* Returns are JSON objects (DataFrames serialized as records); `null`
  results from the library become empty `rows: []`.
* **Notes.** A page with no rows carries `note`, a string saying what was
  checked and what to try next: a vocabulary miss names the closest
  existing types or the frequent values; a relation search names the
  relations the tool cannot show. Read it before retrying.

## 3. Proposed tools

Names are unprefixed (the MCP server name `timelink` already namespaces
them in clients). 26 tools in eight groups.

### A. Discovery

#### 3.1 `list_projects`

List the Timelink projects under the configured home **plus every
project registered on the machine** (§6.8). Projects are detected
structurally — a directory with a `.timelink-project` marker, or a
`database/`, `structures/` or `sources/` child — not from database
files, so projects whose sources were never imported are listed too
(`has_database` and `databases` show the gap). Each entry carries a
`source` field: `home` (discovery under the root) or `registry`
(registered anywhere on the machine via `timelink project add`); a
project both discovered and registered appears once, as `registry`. An
entry named `mhk-PROJECT` is the folder of a legacy MHK home, renamed so
by `timelink migrate mhk` (§3.1b): the plain name is then the migrated
project.
Orientation entry point: this first, then `list_databases` for the
databases.

| Param | Type | Default | Notes |
|---|---|---|---|
| `directory` | string | env search root | override the root for this listing |

Library calls: `timelink.api.projects.get_timelink_projects(root)`
(package-level structural discovery, shared with the webapp and the
CLI; the MCP tool delegates to it).

Returns: `{root, projects: [{name, path, relative_path, marker,
has_database, has_structures, has_sources, inside, databases: [{name,
path}]}], project_count, databases_without_project}`. `inside` is the
enclosing project's relative path, set for git-submodule subprojects
nested in a parent project's sources; `is_home` marks the
single-project-home root (the root itself has the layout); home
infrastructure such as the multi-project `system` directory is not a
project, and sqlite files under it are counted in
`databases_without_project`.

#### 3.1b `scan_mhk_home`

Read-only advisory view of a legacy MHK home: what
`timelink migrate mhk --dry-run` would do, without touching anything.
For each project under the home's `sources/` (nested git-submodule
subprojects included): the identification files it has, the
link-migration strategy that applies (`exports` | `mariadb` | `none`)
and `link_plan`, a sentence saying how its identifications are taken.
The migration imports the identification files of the project, then
compares the result with the MHK database and, for what the files left
behind, offers to import it straight from the database (`add-missing`
or `replace`; see `linking.md` §6). Each identification file says in its
header which MHK database and user it was generated from: `ident_from`
gives it per file, and `ident_from_other` the files that come from none
of the MHK users of the project — in an old home a file is often from a
database or a user that no longer exists, and the migration then reports
the identifications of the current database as missing. For a project
whose name the project registry has for another folder, `registry_plan`
is `{path, legacy_name}`: the entry of a folder of the MHK home is
renamed `mhk-<name>` and the migrated project takes the plain name; an
entry of any other folder is left and the migrated project stays
unregistered. MHK users are
listed with level, database and whether a password is set — **password
hashes are never returned**. Use it to advise a user planning a
migration; running the migration is a CLI operation, not a tool.

| Param | Type | Default | Notes |
|---|---|---|---|
| `mhk_home` | string | installed MHK home | path to the legacy home |

Library calls: `timelink.mhk.migrate.scan_mhk_home(root)`.

Returns: `{mhk_home, projects: [{name, path, inside, ident_exports,
ident_from, ident_from_other, registry_plan, link_strategy, link_plan,
users, dbnames}], users: [{name, level, dbname, sources_base_dir,
password_set}], mariadb_available}`.

#### 3.2 `list_databases`

List the Timelink databases available on this machine. The configured
root (the timelink home, by default) is searched recursively, so every
project of a multi-project home is listed, each database annotated with
its project — the nearest ancestor directory discovered as a project
by the structural rules of `list_projects` (§3.1).

| Param | Type | Default | Notes |
|---|---|---|---|
| `db_type` | `sqlite\|postgres\|all` | from env | restrict to one engine |
| `directory` | string | env search root | sqlite only — override the root for this listing |

Library calls: `get_sqlite_databases(root)` → `list[str]` (recursive
walk, same discovery the CLI's `timelink db list` does from the working
directory); `get_postgres_dbnames()` (needs the `timelink-postgres`
Docker container running).

Returns: `{default_db_type, sqlite_root, databases: [{name, project,
db_type, path}]}` (path only for sqlite); `project` is null for
databases outside any project. Only `*.sqlite` files are listed and
connectable — the extension `TimelinkDatabase` opens.

#### 3.3 `db_info`

Connect to a database and report its contents: row counts per table,
available entity classes, views, database (alembic) version, and how much
of it is identified. This is the "what is in this database" entry point,
equivalent to the `tlnb.print_info()` / `tlnb.table_row_count_df()` cells
in the tutorial.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |

Library calls: `TimelinkDatabase(db_name, db_type)` (cached);
`db.table_row_count()`; `db.get_models_ids()`; `db.view_names()`;
`db.get_database_version()`; `timelink.mcp.tools.identity.identity_summary(db)`.

Returns: `{tables: [{name, rows}], entity_classes: [...], views: [...],
version, kleio_server_attached: bool, identity, note}`. `identity` is
`{real_entities, real_entities_by_user,
real_entities_without_occurrences, links, links_by_status,
linked_occurrences, identification_relations,
identification_missing_destination}`; `note` reads the counts the way the
data means them (persons are source occurrences) and names the identity
tools.

#### 3.4 `db_schema`

Describe one entity class / table / view (columns, types, foreign keys), or
list the Kleio-group → ORM-class mapping when called without a target —
this tells the agent which `entity_type` values and which attribute-bearing
groups exist. Mirrors the `A2-database-explore.ipynb` cells
(`get_models_ids()`, `describe(model, show=True)`).

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `model_or_table` | string | none → list group/model mapping |

Library calls: `db.describe(argument)`; `db.get_columns(name)`;
`Entity.group_models` for the group mapping.

Companion to this tool, the server carries the agent guide (§3.20): the
`structure` topic holds the conceptual model, table/view catalogue,
date/id/wildcard conventions and query recipes. It is packaged in
`timelink/mcp/data/` as the single copy, served by `timelink_guide` and
as resources (`timelink://guide/structure`, and for compatibility
`timelink://schema/<database>`).

### B. Search by attribute

#### 3.5 `attribute_values`

Vocabulary of one attribute type: distinct values with the number of
distinct entities and first/last dates. The agent's tool for "what are the
possible values of `naturalidade` / `grau` / `jesuita-entrada`?" before
searching.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `the_type` | string | required |
| `groupname` | string \| string[] | none (all groups) |
| `dates_between` | [from, to] | none |
| `row_limit` | int | 50 |

Library call: `timelink.pandas.attribute_values(...)` → DataFrame indexed
by `value` with `count`, `date_min`, `date_max`. `the_type` matches
exactly — discover types with `attribute_types` (§3.6).

#### 3.6 `attribute_types`

Attribute types present in one database: one row per `the_type` with the
number of entities carrying it, the number of distinct values and the
first/last dates. The missing first step of the
attribute-values-before-search pattern — the question "which types
exist?" had no tool before this one.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `groupname` | string \| string[] | none (all groups) |
| `dates_between` | [from, to] | none |
| `row_limit` | int | 50 |

Library call: `timelink.pandas.attribute_types(...)` → DataFrame indexed
by `the_type` with `count`, `values`, `date_min`, `date_max`.

#### 3.7 `find_entities_by_attribute` *(workhorse)*

Entities having a given attribute, with value/date/name filters, optionally
enriched with further attributes. This is the tutorial's main search cell.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `the_type` | string \| string[] | required | e.g. `"naturalidade"`, `"jesuita-entrada"` |
| `the_value` | string \| string[] | none | e.g. `"Soure"` or `"Coimbra%"` |
| `entity_type` | string | `"person"` | one of `db_schema` values (`person`, `object`, `act`, `entity`, dynamic classes) |
| `show_elements` | string[] | `["name"]` | entity columns to include |
| `more_attributes` | string[] | none | extra attribute types joined as columns |
| `dates_in` | [after, before] | none | exclusive bounds |
| `name_like` | string | none | LIKE filter on entity name |
| `row_limit` | int | 30 | |

Library call: `timelink.pandas.entities_with_attribute(...)`.

Returns rows keyed by entity id with `name`, the attribute value, date,
obs, line/level (provenance in the source), plus one column per
`more_attributes`.

#### 3.8 `find_persons_by_name`

Persons whose name matches a pattern (or a fuzzy match with particles
removed).

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `name` | string | required, `%` wildcards allowed |
| `similar` | bool | `false` (library strips `de/da/dos/...` and inserts `%` between components) |
| `row_limit` | int | 30 |

Library call: `timelink.pandas.pname_to_df(name, similar=...)` →
`id, name, sex, obs`.

#### 3.9 `entity_attributes`

All attributes of one or more entities (the "person profile" table), with
optional include/exclude attribute filters. Tutorial cell: `id = '140338';
group_attributes([id], db=...)` sorted by date.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `ids` | string[] | required |
| `entity_type` | string | `"person"` |
| `include_attributes` | string[] | none |
| `exclude_attributes` | string[] | none |
| `show_elements` | string[] | `["name"]` |
| `row_limit` | int | 100 |

Library call: `timelink.pandas.group_attributes(group=ids, ...)` → rows
`the_type, the_value, the_date, attr_obs` per id.

#### 3.10 `entity_details`

Full rendering of an entity (and, optionally, its containing source/act
hierarchy) in Kleio notation — the richest view of one entity, including
inline relations and observations. Tutorial cell:
`p = tlnb.db.get_person(id); print(p.to_kleio())`.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `ids` | string[] | required (≤ 5 per call) |
| `format` | `kleio\|markdown` | `kleio` |

Library calls: `db.get_entity(id)` / `db.get_person(id)`;
`entity.to_kleio()`; `entity.to_markdown()` where available
(`Relation.to_markdown` exists).

### C. Relations

#### 3.11 `find_relations`

Search the relation space by type, value, date and/or the parties involved.
Built on the `nrelations` view (relations joined with `named_entities` on
both sides), which yields both parties' ids and names. **Coverage:** only
relations between named entities (persons, objects, geoentities) are in
the view; participation in acts (`function-in-act`, person → act) and
relations with a missing party are not returned. An empty result carries a
`note` saying how many matching relations exist and where to get them
(`act_participants` / `entity_acts`, §3.23–3.24).

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `relation_type` | string | none, LIKE allowed (e.g. `parentesco%`, `kinship%`) |
| `relation_value` | string | none |
| `origin_id` / `destination_id` | string | none |
| `origin_name` / `destination_name` | string | none, LIKE allowed |
| `dates_in` | [after, before] | none |
| `row_limit` | int | 30 |

Library calls: `db.get_view("nrelations")` + `db.select(...,
as_dataframe=True)` with the filters. View columns: `relation_id,
origin_id, origin_name, destination_id, destination_name, relation_type,
relation_value, relation_date`.

#### 3.12 `entity_relations`

Relations of one entity, outgoing and/or incoming, with the name and
class of the other side — the relations between named entities (kinship,
professional, ...); participation in acts is not included (same coverage
as §3.11, and the `note` of an empty result says so). This is the "explore
the relations of X" tool; the agent chains it to drill into specific
counterparts. The meta-relations have tools of their own: participation
in acts in §3.23–3.24, identity in §3.21–3.22.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `id` | string | required |
| `direction` | `out\|in\|both` | `both` |
| `relation_type` | string | none |
| `row_limit` | int | 50 |

Library calls: `Entity.get_entity(id, session)` → `rels_out` / `rels_in`
(or the same `nrelations` query filtered by `origin_id`/`destination_id`).
Each row: `direction, relation_type, relation_value, relation_date, obs,
other_id, other_name, other_class`.

### D. Sources and updating

#### 3.13 `translate_sources`

Request translations on the Kleio server for the sources that are stale
(source newer than translation), without waiting. First step of the update
pipeline; the agent follows it with `wait_for_translations` (or polls
`get_import_status`) and then `import_from_sources`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `path` | string | project sources | Kleio-server-relative path; default scopes to the database's project (`projects/<p>/sources` in a multi-project home, `sources` in a single-project one) |
| `recurse` | bool | `true` | |
| `force` | bool | `false` | request translation of every file, not only stale ones |

Library calls (the first block of `db.update_from_sources`,
`database_kleio.py`): `kserver.get_translations(path, recurse,
status="T")` (all files when `force`), then
`kserver.translate(kfile.path, recurse="no", spawn="no")` per file. The
wrapper remembers the requested paths (the server process is stateful) for
`wait_for_translations`.

Returns: `{requested: [{path, status}], count, kleio_server}` — the
status each file had when the translation was requested (`T` normally,
anything with `force`).

#### 3.14 `wait_for_translations`

Block until the translations requested by the last `translate_sources`
call reach a terminal status (`V` valid, `W` warnings, `E` errors), then
report. Bounded by `max_wait`, so the tool call stays short — the agent
re-invokes while files are still pending, and can interleave other calls.
Gives the agent visibility into a pipeline the library otherwise hides
inside one blocking call.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `files` | string[] | none → paths from last `translate_sources` | explicit override |
| `max_wait` | int | `120` | seconds; return with `still_pending` after this |

Library calls: polling loop over `kserver.get_translations(path,
recurse)` with the retry semantics of `db._wait_for_translations`
(`database_kleio.py`): a file that reverts from queued/processing (`Q`/`P`)
back to `T` failed and is re-requested **once**; a second failure ends
with an error. The wrapper re-implements the loop on the public
`get_translations` so it can return per-file outcomes (the library method
only logs them). Progress notifications may be emitted while polling.

Returns: `{finished: [{path, status}], failed: [{path, reason}],
still_pending: [path], waited_seconds}`.

#### 3.15 `import_from_sources`

Import into the database the files whose translations are ready and that
are new or updated since the last import. Final step of the update
pipeline.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `path` | string | project sources | default: the database's project sources |
| `recurse` | bool | `true` | |
| `force` | bool | `false` | import every translated file, ignoring import status |
| `with_import_errors` | bool | `false` | retry files that previously failed to import |
| `with_import_warnings` | bool | `false` | retry files imported with warnings |
| `with_translation_errors` | bool | `false` | import translations that finished with errors |
| `with_translation_warnings` | bool | `true` | import translations that finished with warnings |
| `match_path` | bool | `false` | match database records by full path, not filename |

Library calls (the import block of `db.update_from_sources`):
`kserver.get_translations(path, recurse, status="V")` plus `W`/`E` per the
flags; `db.get_need_import(files, with_import_errors,
with_import_warnings, match_path)` (skipped when `force`);
`timelink.kleio.importer.import_from_xml(kfile.xml_url, session,
options={return_stats, kleio_token, kleio_url, mode: "TL"})` per file.

Returns: `{imported: [{path, stats}], skipped: [{path, reason}]}` — the
per-file import stats the library only logs.

#### 3.16 `get_import_status`

Import/translation status of the Kleio files relative to this database —
the agent's "what would the update pipeline do / what happened" view.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `path` | string | `""` |
| `recurse` | bool | `true` |
| `status` | `N\|U\|I\|W\|E` | none |

Library calls: `db.get_import_status(path, recurse, status)`; underlying
`kserver.get_translations(...)`. Returns per file: translation status
(`V/W/E/T/P/Q`), errors, warnings, import status (`N/U/I/W/E`).

#### 3.17 `get_import_report`

The import error/warning report stored in the database for one file.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `file` | string | required (name or full path) |
| `match_path` | bool | `false` |

Library call: `db.get_import_rpt(path, match_path)` → text.

#### 3.18 `get_translation_report`

The Kleio-server translation report for one file.

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `file` | string | required (Kleio server path) |

Library call: `db.get_kleio_server().get_report(rpt_url)` → text
(pattern from `TimelinkNotebook.get_translation_report`).

#### 3.19 `kleio_server_info`

URL, Kleio version, home directory and health of the attached Kleio server
(no token). For diagnosing failed updates. Library calls:
`kserver.get_version_info()`, `kserver.get_url()`, `kserver.get_kleio_home()`.

### E. Guide

#### 3.20 `timelink_guide`

One topic of the agent guide, as markdown — the reference an agent should
read before designing a search. The same text reaches agents three ways:
the `overview` topic is the server's `instructions` (sent at connect),
every topic is a tool call away, and every topic is a static resource at
`timelink://guide/<topic>`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `topic` | string | `overview` | `overview`, `structure`, `linking`, `strategies` (`schema` = `structure`) |

Library calls: `timelink.mcp.guide.load_topic(topic)` reads the packaged
file (`timelink/mcp/data/<file>.md`; the registry is `guide.TOPICS`).

Returns: the topic text. An unknown topic raises, listing the topics.

Topics: `overview` — what the data means, the workflows, the topic index
(kept short: it sits in every session); `structure` — the conceptual
model, tables, views, conventions, recipes (`db-structure.md`); `linking`
— occurrences vs real entities, identity relations, links, statuses,
users, pitfalls (`linking.md`); `strategies` — the canonical query
playbooks and what the Python package offers beyond the tools
(`strategies.md`). Edit the files in `timelink/mcp/data/`; they ship
through the `mcp/data/*` package-data glob.

### F. Identity

#### 3.21 `find_real_entities`

List the real entities of a database — the people behind occurrences, as
resolved by entity resolution — with the user asserting them, the status
and the number of linked occurrences. Real entities belong to users
(`rentities.user`): without `user`, the list mixes every user's
identifications.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `user` | string | none | real entities asserted by this user |
| `status` | string | none | status name, case-insensitive (`SOURCE`, `MANUAL`, `AUTOMATIC`, `UNLINKED`, `INVALID`, `MHK`, `N`) |
| `description_like` | string | none | LIKE on the description |
| `min_occurrences` | int | none | `0` includes real entities without links |
| `row_limit` | int | 30 | |

Library calls: SQLAlchemy over `REntity` outer-joined to a grouped count
of `Link` (`timelink.mcp.tools.identity.find_real_entities`), paged in
SQL. No view covers these tables and `service.list_rentities` loads every
link, so neither is used.

Returns: `{rows: [{rid, user, status, description, n_occurrences}],
row_count, truncated, next_offset?}`; an empty result carries a `note`
listing the existing users and statuses.

#### 3.22 `entity_identity`

Who an entity is, for up to 20 ids, accepting occurrence ids and real
entity ids (rids) in one call. For an occurrence: the real entities it
belongs to (one per user, with `status`, `rule`, `source`, `aregister`)
and its `identification` relations read from the `relations` table —
including those whose destination is missing from the database, which
created no link (`destination_exists: false`). For a rid: the real entity
and its occurrences with name, class, group and source.

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `ids` | [string] | required | 1 to 20 |
| `user` | string | none | for occurrences, only this user's identifications |

Library calls: `session.get(REntity, id)` decides the kind; `Link`,
`REntity`, `Entity` and the `named_entities` view are joined directly
(`timelink.mcp.tools.identity.entity_identity`).

Returns: `{database, results: [...]}`, one item per id: `kind =
"real_entity"` (`id, user, status, description, obs, entity_class, inside,
n_occurrences, occurrences: [{entity, user, status, rule, source,
aregister, the_source, groupname, name, occurrence_exists}]`), `kind =
"occurrence"` (`id, name, entity_class, groupname, inside, the_source,
real_entities: [...], identification_relations: [{relation_id, origin,
destination, the_value, the_date, obs, direction, destination_exists}]`),
or `{id, error}`.

### G. Participation in acts

`function-in-act` relations (entity → act, value = the role) are
meta-relations: §3.11–3.12 do not return them, so they get two tools.
Both read `entities`, `relations` and `acts` directly rather than the
`nfunctions` view: they then depend on no view's idea of which classes
are "named", and carry what the view lacks (the act's archival reference
and source, the participant's source). Any class can take part in an act
(in a research database: persons, geoentities, a project-specific
`topico`), and an act can be a project-specific subclass of `act`
(`carta`, `adenda`, `event`).

#### 3.23 `entity_acts`

The acts an entity takes part in, each with its role, in date order —
"list acts for entity X".

| Param | Type | Default |
|---|---|---|
| `database` | string | required |
| `id` | string | required — any class that appears in acts |
| `row_limit` | int | 50 |

Library calls: `relations` (`the_type = 'function-in-act'`, `origin =
id`) joined to `entities` and `acts` on `destination`
(`timelink.mcp.tools.participation.entity_acts`), paged in SQL.

Returns: `{database, entity: {id, entity_class, groupname, name}, rows:
[{relation_id, role, relation_date, act_id, act_type, act_date, act_loc,
act_ref, act_class, act_groupname, act_source}], row_count, truncated,
next_offset?}`. An empty result carries a `note`: entity not found; the
entity takes part in no act; or the id is an act itself (use §3.24).

#### 3.24 `act_participants`

The entities taking part in an act, each with its role, in the order of
the source — "list entities in act A".

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `id` | string | required | the act (`act` or a subclass) |
| `role` | string | none | LIKE filter on the role (`pai`, `geo%`) |
| `row_limit` | int | 50 | |

Library calls: `relations` (`the_type = 'function-in-act'`,
`destination = id`) joined to `entities` and left to `named_entities`
for the name (`timelink.mcp.tools.participation.act_participants`).

Returns: `{database, act: {id, entity_class, groupname, name, the_type,
the_date, loc, ref, obs}, rows: [{relation_id, role, relation_date,
entity, entity_class, groupname, name, the_line, the_order, the_source}],
row_count, truncated, next_offset?}`. An empty result carries a `note`:
not found; the id is not an act (use §3.23); no participant has that
role; the act has no participant.

### H. Provenance

#### 3.25 `entity_source`

Where each entity comes from — "get source of entity X".

| Param | Type | Default | Notes |
|---|---|---|---|
| `database` | string | required | |
| `ids` | [string] | required | 1 to 20 |

Library calls: `entities` left-joined to `named_entities`, then for the
source `entities` left-joined to `sources`, following `inside` up to ten
levels (`timelink.mcp.tools.provenance.entity_source`).

Returns: `{database, results: [...]}`, one item per id: `{id, error}` or
`{id, entity_class, groupname, name, inside, the_source, the_level,
the_order, the_line, source, source_path, note?}`. `source` is the direct
source — `{id, entity_class, the_type, the_date, loc, ref, kleiofile,
replaces, obs, inside}` — and `source_path` the direct source followed by
its parents. `obs` is cut at 600 characters (`obs_truncated: true`): a
source's obs is often a bibliography. Entities not extracted from a
source (real entities, class definitions, authority registers) have
`source: null` and a `note`.

## 4. Example agent workflows

These mirror the tutorial notebook and should work end-to-end with the set
above:

1. **"What databases do we have, what is in them?"**
   `list_databases` → `db_info` → `db_schema` (per interesting class).
2. **"Find people born in Soure that entered the university before 1550."**
   `attribute_values(the_type="naturalidade")` (check vocabulary) →
   `find_entities_by_attribute(the_type="naturalidade", the_value="Soure",
   more_attributes=["uc.entrada","faculdade"])` →
   `entity_attributes(ids=[...])` or `entity_details` for the interesting
   ones.
3. **"Who is related to João de Andrade (id 140338) and how?"**
   `find_persons_by_name(name="%Andrade%")` →
   `entity_relations(id="140338")` → `entity_details` on counterpart ids;
   or `find_relations(relation_type="kinship%")` for the population-level
   question.
4. **"Update the database from the transcription files and tell me what
   happened."**
   `get_import_status` (what is stale) → `translate_sources` →
   `wait_for_translations` (re-invoke while `still_pending` non-empty, or
   poll `get_import_status`) → `import_from_sources` →
   `get_import_status` (after); `get_translation_report` /
   `get_import_report` on any file with errors or warnings.
5. **"Who is this occurrence, and who said so?"**
   `entity_identity(ids=[...])` → the real entities it belongs to, per
   user, with status and rule; `find_real_entities(user=...)` for one
   user's identifications; `db_info` → `identity` for how much of the
   database is identified at all. The `linking` guide topic explains
   statuses and users.
6. **"Who took part in act X, and in which acts does this person appear?"**
   `act_participants(id=act_id)` for the entities in the act with their
   roles; `entity_acts(id=person_id)` for the acts of a person with its
   roles; `entity_details(ids=[act_id])` for the whole act as
   transcribed. The relation tools do not return `function-in-act`; their
   `note` says so when a search comes back empty.
7. **"Where does this fact come from?"** `entity_source(ids=[...])` — the
   source with its archival reference and Kleio file, the line in the
   transcription, and the nesting path of the source.

## 5. Deliberately out of scope (first cut)

* `network_from_attribute` (networkx graphs — visualization-oriented; an
  agent gets the same information from `attribute_values` +
  `find_entities_by_attribute`).
* `query` (raw read-only `SELECT` via `db.select`) — held back from v1
  per the validation decision below; add it if the curated tools prove
  insufficient for real agent questions.
* Write operations other than the import pipeline (creating entities,
  acts, deduplication/`same_as` merges). Identity is read-only here:
  `find_real_entities` and `entity_identity` never write.
* Kleio server lifecycle management (start/stop containers) — the server
  attaches/starts silently; `kleio_server_info` reports state.
* MHK legacy mode (`import_from_xml` with `mode="MHK"`).

## 6. Validation decisions (2026-10-03)

The open questions were answered; the tool set above already reflects the
decisions.

1. **`entity_type` default: keep `person`.** It matches the dominant
   prosopography use case; other types stay one parameter away.
2. **Row limits: default 30, cap 500 — with paging.** The cap stays a
   deployment setting (`TIMELINK_MCP_MAX_ROWS`), and tabular tools gained
   `offset` / `next_offset` paging (§2) so large results are walked in
   pages instead of needing a bigger cap.
3. **`query` escape hatch: hold SQL back.** Raw SELECT is out of v1
   (§5); it is added later only if the curated tools prove insufficient.
4. **Update pipeline: split, so the agent orchestrates.** The single
   blocking `update_from_sources` call is replaced by
   `translate_sources` → `wait_for_translations` → `import_from_sources`
   (§3.14–3.16), each bounded and inspectable, with `get_import_status`
   as the polling view. The one-shot library method remains available to
   the wrapper internally but is not exposed as a tool.
5. **Default `db_type`: sqlite.** Confirms the env default in §1; Postgres
   remains a `db_type` parameter / env switch away.
6. **Naming: no preference expressed.** Keep the draft's unprefixed names;
   revisit only if a client shows tools without the server namespace and
   collisions appear.
7. **Machine project registry (2026-12-01).** One home per server does
   not cover research projects scattered across the disk (a Kleio home,
   git checkouts, external volumes). The registry —
   `~/.timelink/projects.json`, managed with `timelink project
   add|remove|list` and `register_project()`/`unregister_project()` in
   `timelink/api/projects.py` — lists known projects anywhere on the
   machine. `TimelinkNotebook` auto-registers the project it opens
   (guarded: temp/test paths skipped, `TIMELINK_AUTO_REGISTER=0`
   disables it; never raises). The MCP server unions the registry with
   home discovery: registered projects appear in `list_projects` with
   `source: registry`, their databases join the index under their
   registered name, and the existing `project/name` resolution reaches
   them — no new per-tool parameter. Query tools work for registered
   projects anywhere; the update pipeline stays scoped to the
   configured home's Kleio server and raises with guidance for projects
   outside it (a per-project `kleio_home` registry field is the
   documented next step).
7. **Multi-project homes (revised 2026-10-03, after initial
   implementation).** The original `TIMELINK_MCP_SQLITE_DIR` assumed one
   flat sqlite directory — true only of the single-project layout.
   Replaced by the scheme in §1: `TIMELINK_MCP_HOME` (one root for
   databases and the Kleio server) plus optional
   `TIMELINK_MCP_SQLITE_ROOT` override; the root is walked recursively
   (all four documented home layouts), listings are project-annotated,
   and `database` parameters take `project/name` or a path when a bare
   name is ambiguous. `TIMELINK_MCP_KLEIO_HOME` is gone — a locally
   started Kleio server uses the home; a remote one is attached via
   URL/TOKEN. The source-update tools (§3.14–3.17) follow the same
   principle: their `path` defaults to the database's own project
   sources rather than the whole Kleio server — a whole-server default
   in a multi-project home requests translations for other projects'
   files and trips the library's duplicate-filename check.
8. **Project discovery is structural, not database-driven (added
   2026-10-03, after initial implementation).** `list_databases` cannot
   answer "what projects exist": a project whose sources were never
   imported has no sqlite file to find, so it was invisible. The new
   `list_projects` (§3.1) detects projects by layout — a
   `.timelink-project` marker, or a `database/`, `structures/` or
   `sources/` child directory — and walks into `sources/` so
   git-submodule subprojects are reported as nested. `list_databases`
   project annotations now use the same discovery (nearest project
   ancestor), so the two tools agree; the root itself counts as a
   project only under the strict rule (marker/`database`/`structures`)
   because a bare `sources/` child at the root is the legacy-MHK
   container of projects, not a project; the multi-project `system`
   directory is home infrastructure, never a project. The discovery
   lives in the package (`timelink/api/projects.py`, also exported from
   `timelink.api.database` as `get_timelink_projects`) — following the
   `timelink_home` reference doc, both markers are honored
   (`.timelink-project` marks a project, `.timelink-home` marks a
   multi-project home container) — and `TimelinkWebApp`'s project
   listing was refactored onto it, so the webapp registry gains the
   legacy and marker-based layouts instead of trusting every directory
   under `projects/`. The MCP layer delegates and adds the database
   attachment (`list_projects` output).
9. **Knowledge travels with the server (2026-12-01).** Agents pointed at
   the server received only the tool catalogue: the conceptual model sat
   behind a resource *template* that nothing pushed them to read, and
   each agent designed its own search strategy. The reference now lives
   once, in `timelink/mcp/data/*.md`, and is delivered three ways so that
   no client habit can hide it: the `overview` topic is the server
   `instructions`; every topic is a `timelink_guide` call away (§3.20);
   every topic is a static resource. Rules that agents kept breaking are
   enforced by the results themselves — an empty page says what was
   checked (§2) and `db_info` reports how much of a database is
   identified. Identity became readable (§3.21–3.22) and stays
   read-only: links belong to users and the server has no user identity,
   so `same_as` writes remain out of scope (§5).
11. **Registry names of projects migrated from MHK (2026-12-23).** The
   MHK projects are often in the machine registry already, under their
   MHK folders, and the migrated project needs their name for its
   `project/name` references. Convention: the migrated project takes the
   plain name, and the entry of the MHK folder is renamed `mhk-<name>`
   and keeps its path — `mhk-china-coimbra/<db>` is the MHK folder's
   database, `china-coimbra/<db>` the migrated project's. A name
   registered for a folder outside the MHK home is not touched: the
   project migrates and stays unregistered, which the report says. The
   dry run and `scan_mhk_home` (`registry_plan`) show the names concerned
   before anything is renamed.
10. **Meta-relations get direct tools (2026-12-02).** `function-in-act`
   and `identification` are unlike the relations between named entities
   and deserve direct questions rather than a wider relation search: the
   acts of an entity and the entities in an act (§3.23–3.24), the real
   entity of an occurrence and the occurrences of a real entity (§3.22),
   the source of an entity (§3.25). Calibrating on real databases also
   corrected the date rule of §2: qualifiers and ranges are about four
   dates in ten in one database and escape `dates_in`.

## 7. Implementation status (2026-12-02)

Implemented as the `timelink.mcp` subpackage (nested like `timelink.app`
rather than a top-level `mcp_server/`, so it ships with the timelink
wheel and does not pollute the top-level namespace):

1. **Server** (`timelink/mcp/`): `server.py` (FastMCP assembly, works
   with both mcp 1.x and 2.x), `config.py` (env settings), `databases.py`
   (connection cache; never creates databases; project annotations and
   `list_projects` delegate to `timelink/api/projects.py`, the
   package-level structural discovery of §3.1), `kleio.py` (lazy
   Kleio-server start/attach + translation bookkeeping), `paging.py`
   (row limits/paging), `guide.py` (topic registry and loader),
   `hints.py` (notes on empty results), `tools/` (one module per group,
   plain testable functions + `register(mcp)`). Entry points:
   `timelink-mcp` console script and `python -m timelink.mcp` (stdio).
   Dependency: extra `timelink[mcp]`.
2. **Guide**: `timelink/mcp/data/` — `overview.md` (sent as the server
   instructions), `db-structure.md`, `linking.md`, `strategies.md`; one
   copy of each, served by `timelink_guide` (§3.20), as the static
   resources `timelink://guide/<topic>` and, for compatibility, as
   `timelink://schema/{database}`. `timelink/mcp/AGENTS.md` points at
   them instead of repeating them (its copy of the model and conventions
   had drifted from the packaged one); `docs/mcp-db-structure-draft.md`
   is a pointer.
3. **Tests**: `tests/test_140_mcp_server.py` — builds the reference
   database through the session Kleio-server fixture (as `test_040`),
   configures the MCP context to attach to it, and exercises all 25
   tools including the split update pipeline, the identity tools against
   the `mesmo_que`/`xmesmo_que` assertions of the reference sources, the
   act tools against its baptisms, and the notes on empty results; plus Docker-free tests for settings, the
   guide, the hints, the identity summary on a fresh database, tool
   registration, the project registry and the project layouts of
   `list_projects`.
