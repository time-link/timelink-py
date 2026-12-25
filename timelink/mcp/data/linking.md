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
MHK; treat as valid). A real entity without a `/status=` is imported
with that `N`.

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

## 6. Migrating identifications from an MHK home

MHK, the previous system, kept its identifications in two places: its
MariaDB database (tables `rentities` and `links`) and, when someone
exported them, Kleio files of type `identifications` in the project's
`identifications/` folder (`mhk_identification_<user>.cli`). The
command `timelink migrate mhk` moves a whole MHK home to a Timelink home
and brings the identifications of each project over in this order:

1. **The identification files.** Every Kleio file in
   `PROJECT/identifications/` is imported after the sources, as the
   authority registers of §2. A real entity the file gives without a
   status (an MHK export leaves it out when its database had none) gets
   the legacy `N`. A file that translated with errors is imported with
   what is valid in it, and the errors are reported. The header of a file
   names the MHK database and user it was generated from (`dbase=`,
   `user=`): `scan_mhk_home` and a `--dry-run` report them, per file, in
   `ident_from`, and list in `ident_from_other` the files that come from
   none of the MHK users of the project. In an old home that is common —
   the file is from a database or a user that no longer exists — and the
   same rids are then linked to other occurrences in the current database.
2. **The comparison.** The result is compared with the MHK database,
   real entities by id and links by real entity and occurrence,
   whichever user owns them in Timelink. A link whose occurrence is not
   in the Timelink database cannot be imported and is counted apart, with
   those among them that are absent even from MHK's entity table (dangling
   there too); the others were lost with their source on the way.
3. **The offer.** When the database holds identifications the files did
   not bring over, the migration says which ones, per MHK user, and
   gives the command that imports them straight from the database. Two
   modes:
   - `add-missing` creates only the real entities and links that are
     missing, and changes nothing else.
   - `replace` does that and overwrites the real entities, and the links
     that came from an authority register, with the values of the MHK
     database. Links made by hand or declared in the sources are never
     touched. Nothing is deleted.

```
timelink migrate mhk --from ~/mhk-home --to ~/timelink-home
                    [--projects a,b] [--dry-run] [--with-extras]
                    [--links-from auto|exports|none]
                    [--missing-identifications report|add-missing|replace]
                    [--registry none|FILE] [--skip-users] [--skip-rebuild]
```

`--links-from auto` (the default) is the order above; `exports` imports
the files without comparing with the database; `none` imports no
identification file. `--missing-identifications report` (the default)
prints the offer: at a terminal the command then asks whether to import
now and in which mode; otherwise it prints the two commands, which are
the same command run again with `--missing-identifications
add-missing` or `replace`. Each project comes with its notebooks and
inferences; `--with-extras` adds its `extras`, `etc` and `mappings`
folders. A project already migrated is kept as it is on a second run —
nothing is copied or rebuilt again, but for the notebooks and
inferences it has not yet (none there is overwritten). What an earlier
run left out is imported first (only what was never imported: a source
changed in the Timelink copy since is left alone), then the comparison
and the import take place.

**Translations the Kleio server gives up on.** The server stops
translating a file after some ten errors, and the rest of the file is
lost: a single unclosed quote in an identification file took 788 of its
990 real persons away. The report says of such a file that the server
gave up on it and prints the first error, which says where to look —
the cause can be a few lines above it. A file whose import raised is
reported with the exception.

**Names in the machine project registry.** The migrated project takes the
name of the MHK project, `PROJECT` — the `project` part of `project/name`
database references. The MHK projects are often in the registry already,
under their MHK folders; where `PROJECT` is registered for a folder of
the MHK home, that entry is renamed `mhk-PROJECT` and keeps its path. So
`mhk-china-coimbra/<db>` is a database of the MHK folder and
`china-coimbra/<db>` one of the migrated project. The dry run lists, per
project, what the registry has under the name. A name registered for a
folder outside the MHK home is not touched: the project migrates and
stays out of the registry, and the report says so. `--registry none`
leaves the registry alone; `--registry FILE` is where the names change.

The report gives, per project, how the sources and the identification
files stand (`files`, and the ones `needs_translation`, `translated with
errors`, `not imported`, `imported with errors`), the comparison
(`real entities a/b, links c/d imported`), and the offer. When the files
come from another database or user than the one compared, the offer says
so: a file from elsewhere is not expected to hold the identifications of
the current database. The identifications of a project are not fully
migrated while its offer is open or its files have problems.

For an agent:

- The migration is a command, not a tool. Run `--dry-run` first and show
  the plan — including the registry names it will change; run the
  migration itself only when the user asks for it. In an experiment,
  never use the user's real homes: work in a scratch home and pass
  `--registry none`, which leaves the project registry alone.
- After the migration, `list_projects` shows the migrated projects under
  their names and the MHK folders as `mhk-PROJECT`: tell the user that
  the plain name now means the migrated project.
- When the offer appears, show its message and both commands, and let
  the user choose the mode: `replace` changes identifications that
  exist.
- Afterwards `db_info` → `identity` and `find_real_entities(user=...)`
  show the result. The links brought straight from the database carry
  `aregister = mhk-<database>-<user>` and the status `N`, like those of
  the files. The comparison and both modes can be run again: they add
  nothing when nothing is missing.

## 7. Not implemented

- **Automatic linking.** No engine assigns `AUTOMATIC`; candidates are
  never generated by the package today. Porting the MHK engine is planned
  (`docs/web-migration/record-linking-port.md`).
- **`mode=backup` on authority registers** is stored
  (`aregisters.replace_mode`) and never read: such a file is imported
  like any other.
- **A `VALID` status** — an automatic identification the user confirms,
  weighing like `MANUAL` — is planned for when a linking engine
  produces `AUTOMATIC` links; it does not exist as a value yet.

## 8. For agents that can run Python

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

The migration of §6, without going through the command:

```python
from timelink.mhk.migrate import (
    migrate_mhk_home,             # -> report, with `identifications_offer` and the command of each mode
    import_offered_identifications,  # (report, to_home, mode, ...)     [writes]
)
from timelink.mhk.linking_import import (
    read_mhk_identifications,     # (dbname, user, connection_string=None) -> what the MHK database holds
    compare_identifications,      # (session, original) -> {original, imported, missing, ...}
    import_identifications,       # (database, dbname, user, mode="add-missing", ...)   [writes]
)
```

`import_identifications` takes any `TimelinkDatabase` and the URL of an
MHK database (`timelink.mhk.utilities.get_connection_string(dbname)` for
the installed MHK); it is the same import the offer runs.

`REntity.get_real_entity(occurrence, user, session)` returns the rid for
one occurrence and one user. There is no pandas or networkx helper that
takes rids: to aggregate by real entity, join through `links` yourself.
