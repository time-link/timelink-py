# Linking — occurrences, real entities and identity in Timelink

The `linking` topic of `timelink_guide`. How identity is represented,
where it comes from, how to read it with the tools, and what can be
wrong with it. The tables are described in the `structure` topic; the
call sequences are in `strategies`.

## 1. Two kinds of "person"

- An **occurrence** is one appearance of a person in one source: a row of
  `persons`, with its own id, name as written, and attributes. Most rows
  of `persons` are occurrences. A person mentioned in a baptism, in a
  marriage and in a biographical dictionary is three occurrences.
- A **real entity** is the person behind a set of occurrences: a row of
  `rentities`, with an id called the **rid**. It is produced by entity
  resolution (also called record linking): grouping occurrences that
  refer to the same person.

Real entities are **interpretations**, not transcriptions. They belong
to a **user** (`rentities.user`, `links.user`): two researchers can
resolve the same occurrences differently, and then one occurrence is
linked to two real entities, one per user. Every real entity and link
also has a **status**.

So "how many people are there" has no single answer until a user is
chosen: `persons` counts occurrences, `rentities` counts the real
entities of all users together.

## 2. Where identifications come from

### In the sources: `same_as` and `xsame_as`

A Kleio source can state that an occurrence is the same as another:
`same_as=<id>` for a target in the same file, `xsame_as=<id>` for a
target in another file (structures may declare aliases; the reference
structures use `mesmo_que` and `xmesmo_que`). The translator turns each
into a relation with `the_type = 'identification'`, `the_value = 'same as'`,
`origin` = the occurrence carrying the element and `destination` = the
referenced occurrence, and at import `KleioHandler.newRelation` calls
`REntity.same_as(origin, destination, status=SOURCE)` with
`user = "user"`.

What that produces:

| Situation | Result |
|---|---|
| Neither occurrence is linked (for this user) | A new real entity with a generated rid (`r` + class initial + six digits, e.g. `rp718526`) and two links |
| One of them is already linked | The other occurrence is added to that real entity |
| They belong to two different real entities | The two are merged; the one with the stronger status survives |
| The target is not in the database yet | No real entity and no link for now, and a warning instead of an error: the relation waits for the target and is linked at the end of the import that brings it |

The links get `rule = "same_as('<source file>')"` and `source` = the id
of the source. When a source is reimported, its links are rebuilt from
these relations and marked `rule = "same_as('<file>', 'reimported')"`. A
link made when the target arrived later is marked
`rule = "same_as('<relation id>', 'deferred')"`. So the import order of
the sources does not change which occurrences end up together.

### Authority registers: `identifications$`

An authority register (a Kleio file of type `identifications`) states
real entities directly, with explicit ids, a user and a status:

```
identifications$aregister-tests/Dehergne, Repertoire, ids/.../user=toliveira/mode=backup
    rperson$rp-66/Matteo Ricci/m/status=N
        occ$deh-joao-barradas-ref1
```

`rperson$<id>` (or `rentity$`) defines the real entity — `entities.class`
is then `rperson`, a subtype of `rentity` — and each `occ$<occurrence id>`
adds a link with the register's user and status,
`rule = "attach_to_rentity('<register id>')"` and `aregister` = the
register id. Statuses here are usually the legacy `N` (imported from
MHK; treat as valid).

### By hand: the web UI and the API

A logged-in user links occurrences in the web interface; the service in
`timelink/linking/service.py` calls the same `REntity.same_as` with
status `MANUAL`, `user` = the user's nickname, and
`rule = "same_as('<id1>', '<id2>')"`.

## 3. Statuses and users

`status` is stored by name, on both the real entity and its links:

| Status | Meaning |
|---|---|
| `SOURCE` | Asserted in a source with `same_as` / `xsame_as`, applied at import |
| `MANUAL` | Made by a person, in the web UI or through the API |
| `AUTOMATIC` | Reserved for a linking engine; nothing assigns it today |
| `UNLINKED` | An occurrence taken as a real entity on its own |
| `INVALID` | Invalidated during an import |
| `MHK`, `N` | Legacy: identifications imported from MHK, considered valid |

Only `SOURCE`, `MANUAL` and the legacy values occur in practice today. A
link created without an explicit status defaults to `N`. When a merge
happens, the surviving real entity is the one with the stronger status
(`STATUS_STRENGTH`): confirmed links — `MANUAL`, the legacy `MHK`/`N`,
and the future `VALID` — over `SOURCE` over `AUTOMATIC` over
`UNLINKED`; `INVALID` never survives. Ties break by smaller id, and a
`real_id` argument matching one of the two merged real entities picks
the survivor.

Users seen in real databases: `"user"` for everything that came from the
sources at import; a project or researcher name (`china-coimbra`,
`toliveira`) for authority registers; a nickname for web users. A web
user does not see, or own, the `"user"` links unless their nickname is
literally `user`.

## 4. Reading identity with the tools

| Question | Call |
|---|---|
| Which real entity does occurrence X belong to? | `entity_identity(ids=["X"])` → `real_entities`, one per user, with `status`, `rule`, `source` |
| Which occurrences make up real entity `rp…`? | `entity_identity(ids=["rp…"])` → `occurrences` with name, class and source |
| Who asserted it, and on what grounds? | the link's `user`, `status`, `rule` |
| Which real entities did user X create? | `find_real_entities(user="X")` |
| The largest real entities | `find_real_entities(min_occurrences=10)` |
| How much of this database is identified? | `db_info` → `identity` |

`entity_identity` accepts occurrence ids and rids in the same call and
tells which is which (`kind`). For an occurrence it also lists the
`identification` relations themselves, read from the `relations` table,
with `destination_exists`: an assertion whose destination is missing
created no link, and this is where you see it. A `same_as` that waits for
an occurrence of a source not imported yet has `destination` empty and
the awaited occurrence in `pending_target`.

For a population, always pass `user`: without it you list every user's
real entities side by side, and one person may appear several times.

## 5. What to expect in real data

- **Real entities without occurrences.** A real entity whose links were
  lost or never created still exists. In one research database 128 of
  404 real entities have no link. `find_real_entities` shows them with
  `n_occurrences = 0`.
- **Dangling assertions.** An `xsame_as` whose target is in a source
  that was never imported into this database leaves an `identification`
  relation waiting for it. In one database 878 of 892 assertions are
  like that: the sources exist elsewhere, not here. They are linked as
  soon as those sources are imported.
- **Reimport keeps the identifications.** When a source is reimported, the
  links of its occurrences are saved before the old entities are deleted and
  created again afterwards: those that its `same as` relations declare, and
  also the links made by hand and those of authority registers, each with
  its real entity id. A link is lost only when its occurrence left the
  source, or when the source no longer declares it. `blinks` keeps the
  previous rids as a second safety net.
- **Negative assertions exist.** `the_value = 'not-same-as'` is stored as
  a relation only; it creates nothing and is not checked by anything.
- **Rids are not stable across rebuilds** unless recovered from `blinks`.
  Do not store a rid outside the database and expect it to survive every
  reimport; an `identifications` register with explicit ids is the
  durable way to name real entities.
- **Spelling of names differs per source.** Two occurrences of one
  person can carry names that share little more than a surname and a
  date. That is why linking is an explicit, owned act and not a query
  shortcut.

## 6. Not implemented

- **Automatic linking.** No engine assigns `AUTOMATIC`; candidates are
  never generated by the package today. Porting the MHK engine is planned
  (`docs/web-migration/record-linking-port.md`).
- **`mode=backup` on authority registers** is stored
  (`aregisters.replace_mode`) and never read: such a file is imported
  like any other.
- **A `VALID` status** — an automatic identification the user confirms,
  weighing like `MANUAL` — is planned for when a linking engine
  produces `AUTOMATIC` links; it does not exist as a value yet.

## 7. For agents that can run Python

`timelink.linking.service` (session-taking functions; the two last ones
write):

```python
from timelink.linking.service import (
    get_rid_for,            # (occurrence_id, user, session) -> rid or None
    list_rentities,         # (session, user=None) -> rows with occurrences
    rentity_links,          # (session, rid) -> link rows
    rperson_occurrences,    # (rid, session) -> occurrence entities
    same_as,                # (id1, id2, user, session) -> REntity   [writes]
    unlink_occurrence,      # (occurrence_id, user, session, ...)    [writes]
)
```

`REntity.get_real_entity(occurrence, user, session)` returns the rid for
one occurrence and one user. There is no pandas or networkx helper that
takes rids: to aggregate by real entity, join through `links` yourself.
