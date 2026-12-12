# Timelink database structure — reference for agents

Served by the MCP server as the `structure` topic of `timelink_guide`
and as the resource `timelink://schema/{database}`. It applies to every
Timelink database; what is specific to one database (vocabularies,
classes, how much of it is identified) comes from `db_info` and
`db_schema`. Companion topics: `linking` (identity and entity
resolution) and `strategies` (query playbooks).

The *conceptual model* comes first, then the tables and views an agent
can query, then the conventions that are easy to get wrong, and finally
query recipes mapped to the tools.

Source of truth: `timelink/api/models/*.py`, `timelink/api/database_views.py`.

---

## 1. Mental model

1. **Everything is an entity.** Every person, act, source, object, relation
   and attribute has one row in the `entities` table with a unique string
   `id`. Class-specific data lives in *specialization tables*
   (`persons`, `acts`, ...) sharing the same `id` (joined-table
   inheritance). The entity's class is in `entities.class` (a.k.a.
   `pom_class`); it determines which specialization table completes it.
2. **Attributes are data about one entity** (`attributes` table): a
   `the_type` / `the_value` / `the_date` triple plus provenance. Think
   "property with citation", e.g. type `naturalidade`, value `Soure`,
   date `16010230`.
3. **Relations connect two entities** (`relations` table): origin →
   destination with `the_type` / `the_value` / `the_date`. Two types are
   meta-relations with tools of their own. Participation in an act is a
   relation of type `function-in-act` (origin = the participant,
   destination = the act, value = the role, e.g. `pai`, `emissor`,
   `lugar`): `entity_acts` and `act_participants`. Identity assertions
   are relations of type `identification`: `entity_identity` (§2).
4. **Provenance is everywhere.** Each entity records the `source` id it
   came from, its position in the source (`the_line`, `the_level`,
   `the_order`), its containing group (`inside`), and the Kleio group
   name that produced it (`groupname`). Two databases of the same sources
   have the same ids; different sources generate different ids.
5. **Classes are dynamic, and some are subclasses of others.** The set of
   entity classes is itself stored in the database (`classes` +
   `class_attributes` tables). A Kleio group can specialize another, and
   the database keeps that in two ways:

   - *Many groups, one class.* `person` → `male` → `actor-male` →
     `procurador` are all rows of `persons` with `class = person`; only
     `entities.groupname` remembers the leaf group (`procurador`).
   - *A class of its own.* `topico` is a subclass of `object`
     (`classes.super`, table `topicos`), as `carta` is of `act` (table
     `cartas`). Its rows keep their class (`class = 'topico'`) **and**
     appear in the parent's table (`objects`, carrying the inherited
     `name`). So a search for the parent finds them (`entity_type =
     "object"` returns topics), a search for the subclass returns only
     them, and `db_schema(database, "topico")` shows both sets of
     columns.

   Use `class` / `entity_type` to select a kind of thing and `groupname`
   to select one source structure. Never assume the class list; enumerate
   it with `db_schema`.
6. **Persons are occurrences; real entities are people.** A row of
   `persons` is one appearance of a person in one source: the same
   historical person has several rows, each with its own id and its own
   attributes. The person as such is a *real entity* (`rentities`), tied
   to its occurrences by `links`. Identity belongs to a user and carries
   a status. So "how many persons" has two answers — occurrences in
   `persons`, resolved people in `rentities`. See the `linking` topic.
7. **An act is a record of an event.** A baptism entry, a contract, a
   dictionary article: the act is the source's record, and one event can
   be recorded in several acts. Acts are entities with their own type,
   date, place and provenance. They have no participant columns — the
   participants are the persons *contained* in the act (§5).

## 2. Core tables

### `entities` — one row per entity (the spine)

| Column | Meaning |
|---|---|
| `id` | unique entity id (string; often the Kleio group id, e.g. `140338`) |
| `class` | entity class: `person`, `act`, `source`, `object`, `geoentity`, `attribute`, `relation`, `rentity` (or a subtype such as `rperson`), `aregister`, `class`, or a class the project defined |
| `inside` | id of the entity containing this one (nesting in the source) |
| `the_source` | id of the `source` entity this entity was extracted from |
| `the_order`, `the_level`, `the_line` | position in the source: sequence, nesting depth, line number |
| `groupname` | Kleio group that produced the entity (e.g. `n` for the main person, `pai` for a father) — data dependent |
| `extra_info` | JSON with import-time details: original wording, comments, kleio element names per column |
| `updated`, `indexed` | maintenance timestamps |

### `persons` — specialization of entity (`class = 'person'`)

| Column | Meaning |
|---|---|
| `id` | same as `entities.id` |
| `name` | the name as written in the source (may vary across sources) |
| `sex` | `m` / `f` / empty |
| `obs` | free-text observation |

### `attributes` — properties of an entity

| Column | Meaning |
|---|---|
| `id` | id of the attribute-as-entity |
| `entity` | **id of the entity described** (the join key) |
| `the_type` | attribute type, e.g. `naturalidade`, `grau`, `faculdade`, `jesuita-entrada` — vocabulary is data-dependent |
| `the_value` | attribute value |
| `the_date` | date as string (see §4) |
| `obs` | free text |

Indexed on (`the_type`, `the_value`) — type+value searches are the fast
path. One entity can have many attributes of the same type (values over
time, or from different sources).

### `relations` — connections between entities

| Column | Meaning |
|---|---|
| `id` | id of the relation-as-entity |
| `origin` | id of the subject entity |
| `destination` | id of the object entity |
| `the_type` | relation type, e.g. `function-in-act`, `identification`, `parentesco`, `kinship`, ... — data-dependent |
| `the_value` | e.g. the role/function for `function-in-act` |
| `the_date` | date as string |
| `obs` | free text |

Direction matters: `origin` → `destination`. For persons in acts:
`origin` = person, `destination` = act. For `identification`: `origin` =
the occurrence carrying the assertion, `destination` = the occurrence it
is asserted to be the same as. `destination` is always an *entity* id,
never a real-entity id; the real entity, when one was created, is reached
through `links` (`entity_identity`).

`the_value` is `same as` for a positive assertion. Other values (for
example `not-same-as`) are stored as relations only and never become
links. A `destination` is NULL when the target lives in a source that is
not imported yet, or was reimported without it: a `same as` relation then
keeps the awaited occurrence in
`extra_info` → `destination` → `pending_destination`, and is completed,
and linked, when the occurrence is imported. Rows left by older imports
can still name an entity that is not in the database.

### `acts` — records of events (`class = 'act'`)

`id`, `the_type` (act type), `the_date`, `loc` (place), `obs`.
Participants are not columns: each is a person contained in the act, tied
to it by a `function-in-act` relation whose value is the role (`pai`,
`mãe`, `noivo`, `testemunha`...).

### `sources` — provenance documents (`class = 'source'`)

`id`, `the_type`, `the_date`, `loc`, `ref` (archive reference),
`kleiofile` (the Kleio source file), `replaces`, `obs`. Sources nest
(`inside`): a book contains registers contains entries.

### `objects`, `geoentities` — other named things

`objects`: `id`, `name`, `the_type`, `obs`. `geoentities`: `id`, `name`,
`the_type`, `obs`. Both can carry attributes and relations like persons.

### `rentities`, `links`, `blinks` — real entities (entity resolution)

Every `persons` row is a source *occurrence*. A **real entity** is the
person or object behind several occurrences. It is produced by entity
resolution ("record linking") and stored as:

- `rentities` — one row per real entity: `id` (the *rid*), `user` (who
  asserts this identity), `description`, `status`, `obs`. It is also a
  row of `entities` (`class` = `rentity`, or a subtype such as `rperson`
  when it came from an authority register).
- `links` — one row per (real entity, occurrence, user): `rid`, `entity`
  (the occurrence id), `user`, `rule` (how the link was made, e.g.
  `same_as('dehergne-a.cli')`, `attach_to_rentity('real-entities-x')`,
  `same_as('id1', 'id2')`), `status`, `source` (the source id for links
  made at import), `aregister` (the authority register for links that
  came from one). Unique on (`rid`, `entity`, `user`).
- `blinks` — backup copies of links taken before a source is reimported,
  used to give a rebuilt real entity its previous rid. Not about
  identity itself; ignore unless debugging a reimport.

Two things to expect in real data: a real entity can have **no links**
at all, and the same occurrence can be linked to different real
entities **by different users**. Always read identity per `user`, and
say which user you mean.

`status` is stored by name: `SOURCE` (asserted in a source with
`same_as`/`xsame_as` and applied at import), `MANUAL` (made by a person
in the web UI or API), `AUTOMATIC` (reserved for a linking engine;
nothing assigns it today), `UNLINKED`, `INVALID`, and the legacy
`MHK`/`N` for identifications imported from MHK (treat them as valid).

Rid formats hint at the origin: `rp718526` (generated by `same_as`;
`rp` / `ro` / `rg` for a person, object or geoentity), `rp-718526`
(`make_real`), or an explicit id such as `rp-66` from an authority
register.

Query with `entity_identity` (occurrence → real entity, or rid →
occurrences) and `find_real_entities` (list); the totals are in
`db_info` → `identity`. Details: `timelink_guide(topic="linking")`.

### `classes`, `class_attributes` — the meta-model

`classes`: `id` (class id used in `entities.class`), `table_name`,
`group_name` (default Kleio group for the class), `super` (the parent
class, e.g. `topico` → `object`; the parent's table holds the rows too —
§1.5).
`class_attributes`: how Kleio group elements map to columns.
This is where dynamic classes are declared — enumerate with
`db_schema` (no target) instead of assuming the list above.

### `kleiofiles` — import bookkeeping

`path` (pk), `name`, `structure`, `translator`, `translation_date`,
`nerrors`, `nwarnings`, `error_rpt`, `warning_rpt`, `imported`,
`imported_string`. Powers `get_import_status` and the report tools.
(`syspar` holds system parameters; rarely relevant.)

## 3. Views (pre-joined shortcuts)

| View | Joins | Use for |
|---|---|---|
| `named_entities` | entities ∪ persons/objects/geoentities names | list of named things with `name`, `groupname`, `pom_class`, provenance |
| `nattributes` | named_entities + attributes | attributes with entity name/group |
| `eattributes` | entities + attributes, incl. attribute's own provenance (`a_the_line`, `a_the_level`, `a_groupname`, `a_extra_info`) | the workhorse behind `find_entities_by_attribute` |
| `nrelations` | relations + named_entities on both sides | relation search with both parties' ids and names: `relation_id, origin_id, origin_name, destination_id, destination_name, relation_type, relation_value, relation_date` |
| `nfunctions` | function-in-act relations + named_entities | who did what in which act |

`nrelations` joins both ends to `named_entities` (persons, objects and
geoentities). A relation is **not** in the view when one of its ends is
missing (NULL, an entity that no longer exists, one in a source that was
never imported) or is another kind of entity — typically an act. So
`find_relations` and `entity_relations`, which read this view, never
return `function-in-act` relations; those have their own tools, which
read the tables directly: `entity_acts` and `act_participants` (any kind
of participant, any act class). `entity_identity` reads the `relations`
table too, and reports the missing destinations. `nfunctions` is the
view a coding agent would use for the same question.

## 4. Conventions that are easy to get wrong

* **Dates are strings, not date types — and not always plain.** The
  convention is `yyyymmdd` with partial dates allowed (`1712`, `171203`,
  `17120300` when day unknown). Projects also store Kleio qualifiers and
  ranges — `>1755` (after), `<1645` (before), `>1755:<1758` (between),
  `1527-07-10:1527-12-02` — and in some databases they are a large share
  of the values. `dates_in = [after, before]` is an exclusive string
  comparison: `["1535", "1600"]` matches the plain dates of 1536–1599 and
  silently misses every qualified one. When completeness matters, do not
  filter on date: fetch and read the dates. Never cast to SQL date types.
* **`the_type`/`the_value` vocabularies are data-dependent.** Always list
  the vocabulary first before filtering on values: `attribute_types` to
  see which types exist, then `attribute_values` for the values of one
  type; `naturalidade` in one project is `local-nascimento` in another.
  Values can also be checked with wildcards: `the_value = "Coimbra%"`.
  A search that finds nothing returns a `note` saying what was checked.
* **`class` vs `groupname` vs table name.** `entities.class` selects the
  specialization table; `groupname` is the Kleio group (many groups can
  map to one class — several person-like groups → `person`; §1.5 says
  why). Use `class`/`entity_type` for queries; use `groupname` when you
  want to restrict to one source structure.
* **Ids are strings** even when they look numeric (`'140338'`). Quote them.
* **Duplicate persons are expected — and are not people.** The same
  historical person appears once per source with different ids;
  attributes from different sources attach to different occurrence ids.
  `find_persons_by_name` and the attribute searches return occurrences.
  To group them, use `entity_identity` / `find_real_entities`; never
  assume name equality.
* **Identity relations can dangle.** An `identification` relation may
  point to an entity that is not in the database (its source was never
  imported here, or was reimported). Such an assertion created no link.
  `entity_identity` reports `destination_exists` for each one, and
  `pending_target` for a `same_as` that waits for its occurrence.
* **The relation tools cover relations between named entities.** Kinship,
  professional and similar relations appear in `find_relations` /
  `entity_relations`; participation in acts does not (§3). For acts use
  `entity_acts` and `act_participants`; their empty results say so.
* **`extra_info` JSON** may carry the original wording and comments of a
  value (`...original`, `...comment` columns in pandas results). When
  precision matters, look there.
* **Acts have no participant columns.** `act_participants` lists the
  participants with their roles as rows; `entity_details` on the act id
  renders the whole act with everything it contains.

## 5. Recipes (task → tool)

| Question | Tool / view |
|---|---|
| What values does attribute `naturalidade` have? | `attribute_values(the_type="naturalidade")` (`nattributes`) |
| People born in Soure with extra columns? | `find_entities_by_attribute(the_type="naturalidade", the_value="Soure", more_attributes=[...])` |
| Everything about person `140338`? | `entity_attributes(ids=["140338"])`, then `entity_details` for the Kleio rendering with inline relations |
| Who is this person related to? | `entity_relations(id="140338")` (`nrelations` filtered by `origin_id`/`destination_id`) |
| All kinship relations? | `find_relations(relation_type="kinship%")` (`nrelations`) |
| Participants of act `b1685.1`? | `act_participants(id="b1685.1")` — each participant with its role, in source order; `entity_details(ids=["b1685.1"])` for the whole act as transcribed |
| In which acts does `b1685.1-per1-per2` take part? | `entity_acts(id="b1685.1-per1-per2")` — the acts with its role, by date |
| Who played `pai` in act `b1685.1`? | `act_participants(id="b1685.1", role="pai")` |
| Which real entity does this occurrence belong to? | `entity_identity(ids=[id])` — real entities per user, with status and rule |
| Which occurrences make up real entity `rp718526`? | `entity_identity(ids=["rp718526"])` |
| Which real entities did user X assert? | `find_real_entities(user="X")` |
| How much of this database is identified? | `db_info` → `identity` |
| Where does an entity come from? | `entity_source(ids=[...])` — the source (type, date, place, archival reference, Kleio file), the line in the transcription, and the nesting path of the source |
| What classes/groups exist here? | `db_schema` (lists `Entity.group_models` and `classes`) |
