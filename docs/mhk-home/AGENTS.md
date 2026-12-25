# MHK home — a guide for agents

*(For people: keep this file at the root of the mhk-home, named `AGENTS.md`. It is distributed with [timelink-py](https://github.com/time-link/timelink-py), in `docs/mhk-home/`.)*

This directory is an **MHK home**: the working folder of MHK (Micro History
with Kleio), the system that holds historical sources transcribed in Kleio,
translates them, loads them into a database and lets researchers record that
two occurrences in the sources are the same person. You are working in a
researcher's production data.

The file has three parts: what is here (§2–§7), how to do the usual tasks in
place (§8), and how to move the projects to **Timelink**, MHK's successor,
the Python package `timelink-py` (§9).

Paths are relative to the root of the home, the folder holding this file
(usually `~/mhk-home`; `cat ~/.mhk` gives the exact location).

## 1. Rules

1. **Secrets stay secret.** Never print, copy, quote in a summary or commit:
   `app/.env*` (database password), `system/conf/kleio/` (`.admin_token`,
   `token_db`), `.kleio.json` (Kleio token), `users/*/conf/pwd` (password
   hashes), the login tokens of the users (`mhk.login.token` in
   `mhk_user.properties`), `system/conf/mhk_system.properties` (admin
   password), `system/conf/git-deploy-keys/` (SSH keys). The output of some
   `mhk` commands is secret too (§4.2): `mhk version` and `mhk report` print
   the Kleio token, `mhk config` everything. Filter their output and never
   repeat the raw text. When you need a token, read it into a variable in a
   process and use it; do not echo it.
2. **Sources are hand-made.** A `.cli` file is years of transcription work.
   Do not edit one unless the user asks for that edit. A translation error is
   normally reported, not fixed.
3. **Translating writes files** (§5): it rewrites the `.cli` first line and
   the files next to it. Expect a dirty git tree afterwards.
4. **Ask before anything that is hard to undo**: a commit, a push, a pull
   with local changes, `git reset`, `git clean`, `git checkout -- <file>`,
   `git stash`, deleting files, stopping MHK, an `mhk` command that changes
   the installation (§4.3, §4.5–§4.7), changing a user's settings.
5. **Leave the layout alone.** MHK keeps running from this home. Do not
   reorganize folders and do not run `timelink create upgrade` on the
   projects here: it adds Timelink's folders and marker to them.

## 2. What is here

```
mhk-home/
├── .mhk-home                     marker of the home (holds a date)
├── .mhk-home-manager-init        the home was set up by `mhk init`
├── .kleio.json                   the Kleio server's record of its setup here (url, version); holds its admin token (secret)
├── sources/<PROJECT>/            one folder per project: the research data
├── users/<USER>/conf/            one folder per MHK user
│   ├── mhk_user.properties       level, database, sources folder, automation settings
│   └── pwd                       password hash (secret)
├── system/
│   ├── conf/kleio/stru/          the Kleio structures of the home: gacto2.str (§5)
│   ├── conf/kleio/               Kleio tokens: .admin_token, token_db (secrets)
│   ├── conf/mhk_system.properties   settings of the web application; admin password (secret)
│   ├── conf/git-deploy-keys/     SSH keys the containers use for private repositories (secret)
│   ├── conf/caddy/               reverse proxy configuration, when it is used
│   ├── db/mysql/                 database server files (data/, or data2/ for MariaDB); backup/ holds dumps
│   └── logs/                     kleio/kleio_service.log, tomcat/
└── app/                          how MHK runs: docker-compose.yml, .env* (secrets),
                                  manager (the `mhk` command), scripts/, java/ (the web application)
```

Other files at the root (`httpd.log`, `dumpfile.sql`, notes) are leftovers of
maintenance. Leave them.

### A project: `sources/<PROJECT>/`

| Item | Holds |
|---|---|
| `sources/` | the Kleio sources (`.cli`, `.kleio`) and their translation byproducts (§5) |
| `structures/` | the project's own Kleio structures, when it has any |
| `identifications/` | exports of the users' identifications: `mhk_identification_<user>.cli` (§6) |
| `database/` | SQLite databases built from the sources with Timelink tools; MHK itself does not use it |
| `notebooks/`, `inferences/`, `extras/`, `etc/` | analysis material |
| `.git`, `.gitignore`, `.gitmodules` | most projects are git repositories; some hold other projects as submodules under `sources/` |

A folder of `sources/` that only holds other projects is a grouping, not a
project.

## 3. How MHK runs

MHK is a set of Docker containers, declared in `app/docker-compose.yml`
(compose project `mhk`, so the containers are named `mhk-kleio-1`,
`mhk-mysql-1`, ...), driven by the `mhk` command (§4):

| Service | Host port | What it does |
|---|---|---|
| `mhk` | 8080 | the web application: `http://<host>:8080/mhk` |
| `kleio` | 8088 | the Kleio server: translates the sources; this home is mounted in it as `/kleio-home` |
| `mysql` | 3307 | MariaDB (MySQL 5.7 in older installations): one database per user |
| `portainer`, `caddy` | 9000, 80/443 | container manager and reverse proxy, when enabled |

Translations need only `kleio`: the web application can be stopped while the
Kleio server runs. The imports into the databases are made by the web
application.

## 4. The `mhk` command

`mhk` manages this installation: the containers, the sources and their git
repositories, the databases, the users, the settings. `mhk --help` lists the
commands, `mhk db --help` and `mhk sources --help` the subcommands (the same
texts are in `app/manager_help.txt` and `app/scripts/`). Translations are
not among them: §8.2 and §8.3.

This section follows manager version 5 build 2235, with and without its
later change for deploy keys (§10).

### 4.1 Calling it

`mhk` is a **shell alias** for `sh <this home>/app/manager`, created by
`mhk init` in `~/.bash_profile`, `~/.bashrc` and `~/.zshrc`; next to it,
`mhk.bak`, for the previous copy of the script (`app/manager.bak`). A shell
without the alias — a script, a non-interactive shell, most agents — calls
the script itself:

```bash
sh app/manager --help            # from this folder
sh ~/mhk-home/app/manager ps     # from anywhere
```

Below, `mhk` stands for that.

The script finds the home through `~/.mhk` and reads its settings in
`app/.env`; it needs Docker with Compose. Every run rewrites the three URLs
in `~/.mhk` (leaving `~/.mhk.bak`) and, in the managers that have deploy
keys (§10), makes sure that the git account files of the Kleio container
exist, in `system/conf/git-deploy-keys/`. Both are normal.

**Without a terminal.** Most commands only hand their arguments to Docker
and work from any shell. Three kinds do not:

- those that run a program with a terminal attached stop with `cannot attach
  stdin to a TTY-enabled container because stdin is not a terminal` — and
  `mhk` still exits with code 0, so read its output, not its exit code;
- those that ask a question on the screen get an empty answer, and store it;
- those that ask for a password have nothing to ask with.

They are marked **terminal** below. Hand them to the user to run in one.

### 4.2 Looking at the installation

| Command | Shows | Mind |
|---|---|---|
| `mhk version` | manager version, database type and folder, the paths, the URLs | **prints the Kleio admin token**: use `mhk version \| grep -v "Kleio token"` and never repeat the raw output |
| `mhk ps` (`status`), `mhk services` | the containers of the home; the names of the services | |
| `mhk logs [SERVICE] [--tail N] [-f]` | the logs of one service, or of all | |
| `mhk sources list` | the folders in `sources/` | starts the Kleio container if it is stopped |
| `mhk sources <DIR> status`, `mhk sources <DIR> log` | a repository: §4.4 | |
| `mhk report`, `mhk report status` | every user with their properties; every folder of `sources/` with its remote, its branches and, with `status`, its last five commits | includes `mhk version`, so the token; runs `git fetch` in every repository, on the host |
| `mhk db list`, `mhk db status`, `mhk db processlist`, `mhk db log <DB> [N]` | the MHK databases; their row counts; the connections; the last lines (100) of the import log of one database | use the stored password; start the database container if it is stopped; write their errors to `system/db/mysql/backup/.mysql.errors`, and `status` a `.db_status` file into the current folder |
| `mhk config` | the Compose configuration as Docker resolves it | **full of secrets**: never print or repeat it |

A report that is to be kept or shown should come from `mhk report` with the
token line removed (`grep -v "Kleio token"`).

### 4.3 Running the application

No terminal needed. Ask first: stopping takes the system away from its
users.

| Command | Does |
|---|---|
| `mhk up` or `mhk start [SERVICE...]` | start, in the background (the first time downloads the images) |
| `mhk stop [SERVICE...]` | stop, all of it or one service |
| `mhk restart [SERVICE...]` | restart the containers as they are; a changed setting needs `stop` and then `start` |
| `mhk open`, `mhk kleio`, `mhk portainer` | start the web application, the Kleio server or Portainer and open its page in a browser (`mhk open` prints the address where it cannot) |

The names of the services are those of §3.

### 4.4 Sources and git

Git runs **inside the Kleio container** — `sources/<DIR>` here is
`/kleio-home/sources/<DIR>` there — with the deploy keys of the home, where
there are any (§10). So these commands start the Kleio container when it is
stopped, and may reach private repositories where plain `git` on the host,
with the user's own credentials, does not. The workflow is in §8.5.

| Command | Does |
|---|---|
| `mhk sources list` | the folders in `sources/` |
| `mhk sources clone URL DIR [--recurse-submodules]` | clone into `sources/DIR`: a public repository by `https`, a private one as `git@github-kleio:OWNER/REPO.git`; a URL with a credential in it, and the form `clone URL TOKEN DIR`, are refused (the manager of the image still takes that form: §10) |
| `mhk sources <DIR> status`, `mhk sources <DIR> log [git log options]` | `git status`; the last ten commits, or what the options ask |
| `mhk sources <DIR> <command> [args]` | any other git command there: `fetch`, `pull`, `push`, `diff`, `add`, ... |
| `mhk sources <DIR> git <command> [args]` | the same, with a terminal attached (**terminal**) |
| `mhk sources <DIR> user-info "First Last" email`, `... user-info --show` | set the author of the commits; show it (**terminal** for `--show`) |

Two things to know:

- **The author.** Before any command on a repository the script checks that
  git has an author's name and email there and, if not, asks for them on the
  screen. Without a terminal the answer is empty, and is stored all the
  same. So set the author first with `user-info`, or inspect the repository
  with plain `git` on the host, which needs no author: `git -C
  sources/<DIR> --no-optional-locks status`.
- **`commit` and `stash` are not commands here.** `mhk sources <DIR> commit`
  only checks the author — it prints a number, `11`, and nothing else. To
  commit: in a terminal, `mhk sources <DIR> git commit -m "..."`; or on the
  host, `git -C sources/<DIR> commit`, which uses the same author.

### 4.5 The database

Reading is in §4.2, and with timelink-py in §7. The commands that change
things are **terminal**: they ask for the root password of the database
server on the screen, and some print it, or the whole of `app/.env`.

| Command | Does |
|---|---|
| `mhk db dump` (`backup`) | a dump of every database to `system/db/mysql/backup/all_databases.<date>.sql` |
| `mhk db export <DB>` | a dump of one database, same folder |
| `mhk db import /backup/<FILE>` | load a dump from that folder (`mhk db import` lists the files): rewrites the databases, then upgrades them and sets the root password back to MHK's default. Run it with the web application stopped (`mhk stop mhk`): users connected to a database block the import |
| `mhk db copy <OLD> <NEW>`, `mhk db create <DB>` | copy a database; create an empty one |
| `mhk db password` | change the root password; prints `app/.env`; restarts the database and the web application |
| `mhk db exec <command>`, `mhk mysql` | run a tool of the server's container (`mysqlcheck -uroot -p <DB>`, `mysqlshow -uroot -p --count <DB>`); open a client |
| `mhk db upgrade`, `mhk db fix-permissions` | after an import; `fix-permissions` sets the default password |
| `mhk db ptest` | test a password; prints the stored one first |
| `mhk db migrate`, `mhk db host-dump`, `mhk db host-list` | a MySQL server installed on the host computer: installations before 2019 |

### 4.6 Users

**Terminal** only: `mhk user` runs the manager's Java program in a container
and asks its questions on the screen. `mhk user --help` lists the commands,
`mhk user properties --help-names` the properties.

| Command | Does |
|---|---|
| `mhk user create` | a user: its folder in `users/`, its database, its password |
| `mhk user password` | change a user's password |
| `mhk user properties <USER>` | list the user's properties (§7); `... set PROP VALUE` and `... remove PROP` change them |
| `mhk user token <USER> [--remove]` | make, or remove, a login token: with it in the URL a browser is logged in as the user, no password asked. A secret |

MHK may need `mhk stop` and `mhk start` for a change to take effect. An
agent reads the properties without the command: they are plain text in
`users/<USER>/conf/mhk_user.properties`.

### 4.7 Settings and maintenance

The settings are `app/.env` (the ports, `TAG`, `DATABASE_TYPE`, `MHK_HOST`,
`HEADER_BGCOLOR`, the database password), `app/.env_kleio` (the Kleio
server) and `~/.mhk` (the paths). `mhk set-var FILE VARIABLE VALUE` replaces
a variable in a file, a relative path being taken from the current folder,
and leaves a `.bak` copy next to it — the script's own example is `mhk
set-var ~/.mhk KLEIO_SERVER_WORKERS 6`.

| Command | Does |
|---|---|
| `mhk use-tag TAG` | the version of the images to run, from the next `mhk update` on (`latest`, or a version) |
| `mhk set-host NAME` | `MHK_HOST`: the name of this machine, in the URLs |
| `mhk header-color COLOR` | `HEADER_BGCOLOR`: the colour of the header of the web pages |
| `mhk use-mariadb`, `mhk use-mysql` | `DATABASE_TYPE`: the database server, and so the data folder, used from the next start on |
| `mhk update [--local] [--force]` | below |
| `mhk prune` | removes every stopped container and every dangling image of the machine, MHK's or not |
| `mhk push` | publishes the images of MHK: for the maintainers of MHK, never here |
| `mhk init` | from the home's folder, once after an installation: writes `~/.mhk`, the aliases (keeping `.bak` copies of the shell files) and `.mhk-home-manager-init` |
| `mhk migrate`, `mhk migrate-mariadb` | from an installation before 2019 (it needs `~/mhk.properties`; its databases come with `mhk db migrate`); from MySQL 5.7 to MariaDB (prints the steps) |
| `MHK_DEBUG=MANAGER mhk ...` | traces the script, with the secrets it reads: never |

`mhk update` asks before stopping MHK (`--force` skips the question), stops
it, and runs the installer of the manager image. The installer adds the
files that are missing (a home without `sources/demo` gets the demo
sources) and replaces, with the versions of its image, `app/` (the manager
and its scripts, `docker-compose.yml`, the web application) and
`system/conf/kleio/stru/gacto2.str`. It keeps `app/.env*`, `sources/`,
`users/` and `system/db/`, and the previous manager as `app/manager.bak`. A
change made by hand to `docker-compose.yml` or to `gacto2.str` is lost: copy
it somewhere else first.

`mhk update`, `mhk prune` and `mhk push` are for the user to decide: ask,
and suggest `mhk db dump` before an update.

## 5. Kleio sources and translations

A source is a text file in Kleio notation. Each line is a **group**:
`name$id/positional values/element=value/element=value`. Indentation nests
groups. A real case:

```
kleio$gacto2.str/prefix=CSBC/translations=22
   fonte$Obituario_csbc/data=1337-1411/tipo=obito e aniversario/loc=...
      inscricao$obituario_csbc0101/01/01/9999/obito/fol=.../loc=Coimbra/sumario=...
         doador$André/id=obituario_csbc0101-Andre
            ls$titulo/Dom
            rel$sociabilidade/benfeitor/Colegiada de S. Bartolomeu/obsbc0101
         donatario$Colegiada de S. Bartolomeu/id=obsbc0101
         bem$1 vinha/id=obituario_csbc0101-obj1-4
```

The first line names the **structure** the file follows. A translation turns
it into XML that the database import reads. For `name.cli` the Kleio server
writes, next to it:

| File | Holds |
|---|---|
| `name.xml` | the translation: what gets loaded into the database |
| `name.rpt` | the translation report: every `WARNING:` and `ERROR:` line with its line number, and at the end `N errors.` and `N warnings.` |
| `name.err` | the report's header and counts (the error lines themselves are in the `.rpt`) |
| `name.org`, `name.old` | the source as it was, and its previous version |
| `name.files.json`, `name.ids` | written by recent server versions only: the files of the translation and **the structure file that was used** (`"stru"`); the ids of the file |

Status of a file at the Kleio server: `V` translated without problems, `W`
with warnings, `E` with errors, `T` needs translation (source newer than the
translation, or never translated), `P` being translated, `Q` queued.

A translation **changes the `.cli` too**: the server rewrites its first line
(`/translations=N`) and `.org`/`.old`.

### The structure: `system/conf/kleio/stru/gacto2.str`

The structure is the schema of the sources: it defines which groups exist,
which elements each takes, which are positional and in what order, which are
required, and which groups may nest in which. `gacto2.str` is the generic
structure of MHK ("Generic structure for the Source-Act-Person model"):
sources, acts of many kinds (baptisms, marriages, wills, deeds…), the roles
people play in them (godfather, buyer, testator…), kinship, places, and the
authority registers that record identifications. Next to it,
`gacto2.str.json` is the compiled form the translator reads and
`gacto2.srpt` the report of its last check.

A group is defined by a `part`, an element by an `element`. Example, the
record of an identified person:

```
part name=rperson;
     position=id,sname,sex;      ← given positionally, in this order, after rperson$
     guaranteed=id,sname,sex;    ← required
     also=status,user,obs;       ← optional, by name (/status=N)
     part=occ,ls,atr,rel         ← the groups allowed inside
```

Other keys: `arbitrary=` lists more groups allowed inside; `source=` makes a
group extend another: every role (`doador`, `celebrante`, `testador`…)
extends `actorm`, the female forms (`doadora`, `testadora`…) extend
`actorf`. To see what a group accepts:

```bash
grep -n "part[[:space:]]*name=<group>;" -A 6 system/conf/kleio/stru/gacto2.str
```

Which file is the schema of a given source:

- The report names the structure: `grep -m1 "^Structure:" <file>.rpt`. It is
  the name in the source's first line, normally `gacto2.str` (older sources
  may name another, such as `gacto.str`).
- A project's own copy wins: `sources/<PROJECT>/structures/<name>`.
- Otherwise the server uses its default structure, which MHK sets to
  `system/conf/kleio/stru/gacto2.str` (the Kleio settings of the home are in
  `app/.env_kleio`); depending on the server version the file recorded can be
  a copy shipped with the server.
- The file actually used is recorded, with its path, in the source's
  `name.files.json` (`"stru"`), where the server writes that file. When in
  doubt, read it there.

Do not edit a structure: a change affects the translation of every source
that uses it, and `mhk update` replaces `gacto2.str` with the version of its
image (§4.7) — what a project needs of its own belongs in the project's
`structures/` folder. Report a group or element that a source uses but the
structure does not define; the user decides whether the source or the
structure is wrong.

## 6. Identifications

An identification says that occurrences in the sources (a person in a
baptism, the same person in a will) are one real person or object. MHK keeps
them in two places:

- in the **database**, tables `rentities` (the real entities) and `links`
  (which occurrence belongs to each), per user;
- in **exports**, `sources/<PROJECT>/identifications/mhk_identification_<user>.cli`,
  written by the web application (*Export identifications*) or by its
  automation. An export is a Kleio file of type `identifications`: real
  entities (`rperson$<id>/name/sex/status=N`) with their occurrences
  (`occ$<id>`).

They are the part of a project that cannot be rebuilt from the sources. They
matter for everything in §9.

## 7. Users and databases

A user is a folder in `users/`. `mhk_user.properties` says what the user
may do (`mhk.user.level`: 1 search only, 2 search and identification, 3
translation and import), the database the user works on (`mhk.dbname`) and
the project folder it is loaded from
(`mhk.sources.base.dir=sources/<PROJECT>`), and may switch on automation:
`mhk.import.auto` (load translated sources into the database, every
`mhk.import.auto.delay` seconds; `yes` takes only the files without errors
or warnings, `yes-with-warnings` also those with warnings), `mhk.git.pull.auto`
and `mhk.import.pull.before` (a `git pull` before that),
`mhk.export.identifications` (export the identifications periodically).
`mhk user properties --help-names` lists every property.

So in MHK a *database* belongs to a user and a *project* is a folder of
sources; several users can have a database built from the same folder.

With timelink-py installed (§9.2) the databases can be read without
handling a password: the package takes it from the home.

```python
from sqlalchemy import text
from timelink.mhk.utilities import get_dbnames, get_engine

print(get_dbnames())                       # the databases of the MHK server
with get_engine("<database>").connect() as conn:
    print(conn.execute(text("select count(*) from entities")).scalar())
```

The tables are MHK's (`entities`, `attributes`, `relations`, `acts`,
`rentities`, `links`, ...). Read them like this; MHK, and the migration of
§9, write in them.

## 8. Tasks in place

Read first, act on request: for each task below, the first commands only read.

### 8.1 Is MHK running?

```bash
mhk ps                      # the containers of this home
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8088/   # the Kleio server
```

The web application is `http://localhost:8080/mhk`.

### 8.2 Translation status and errors

Without the shell, in the web: `mhk kleio` opens the status page of the
server, with every file, its status and its report.

With timelink-py installed (§9.2), attached to the running MHK server (it
takes the token from the container; you never handle it):

```python
from pathlib import Path
from timelink.kleio.kleio_server import KleioServer

server = KleioServer.get_server(kleio_home=str(Path("~/mhk-home").expanduser()))  # this home
for f in server.get_translations(path="sources/<PROJECT>/sources", recurse=True):
    print(f.status.value, f.errors, f.warnings, f.path)
report = server.get_report(f)          # the text of a file's .rpt
```

In the shell:

```bash
P=<PROJECT>
grep -rlE "^[1-9][0-9]* +errors" "sources/$P/sources" --include="*.rpt"   # reports with errors
grep -hE "^ERROR" "sources/$P/sources/<file>.rpt"                          # the error lines
find "sources/$P/sources" -name "*.cli" | while read -r f; do
    [ "${f%.cli}.xml" -ot "$f" ] && echo "stale: $f"; done                 # translated before the last edit
```

Report errors by file and line, with the text of each; say what the
translator expects (the message says it) and what the source has.

### 8.3 Request a translation

Ask first: it rewrites files (§5) and, with the web application running,
the import automation then reloads them into the databases of the users.

```python
server.translate("sources/<PROJECT>/sources/<file>.cli", recurse="no", spawn="no")
```

Then poll `get_translations` until no file is `P` or `Q`, and read the
reports again. Translate a folder with the folder's path and
`recurse="yes"`. One file at a time: a folder of large sources can keep the
server busy for a long time. Removing translations
(`server.translation_clean`) deletes the `.xml` and reports: only when the
user asks.

### 8.4 Fixing an error found in a source

Show the line. If the user wants it changed, change only that, in a way the
structure accepts, and translate the file again to confirm. Never silence an
error by editing the report or the `.xml`.

### 8.5 Git

Each project is usually its own repository, with a remote on GitHub; some
have submodules under `sources/` (`git -C sources/<PROJECT> submodule status`).

```bash
mhk report status | grep -v "Kleio token"  # every repository: remote, branch, last commits (§4.2)
git -C "sources/<PROJECT>" --no-optional-locks status --short
git -C "sources/<PROJECT>" diff --stat
```

`mhk sources <PROJECT> status` and `mhk sources <PROJECT> log` give the
same from inside the Kleio container, and `mhk sources <PROJECT> commit`
commits nothing (§4.4).

- **Translation dirties the tree.** In many MHK repositories the byproducts
  (`.xml`, `.rpt`, `.err`, `.json`) and the first line of the `.cli` are
  tracked, so a translation shows up as changes. Before proposing a commit,
  see what the repository tracks: `git -C <repo> ls-files | sed 's/.*\.//' |
  sort | uniq -c`. Follow its convention; do not add an ignore rule or
  remove tracked files unless the user asks.
- **Show, then commit.** List what would be committed, with the diff of the
  `.cli` files, and wait for the user's agreement. Commit messages say what
  was transcribed or corrected.
- **Private repositories** are reached with the deploy keys in
  `system/conf/git-deploy-keys/`, which the containers have: use
  `mhk sources <DIR> pull`, `mhk sources <DIR> push`, `mhk sources <DIR>
  fetch`. Plain `git` on the host uses the user's own credentials.
- **Pull with local changes** can conflict: `stash` only with the user's
  agreement; prefer committing the local work first.
- **File names have spaces and accents**: always quote paths.

### 8.6 Backup

`mhk db dump` writes a dump of every database to `system/db/mysql/backup/`.
The sources are safe where the repositories are pushed.

## 9. Migrating to Timelink

### 9.1 What changes

| | MHK | Timelink |
|---|---|---|
| Project | a folder `sources/<PROJECT>` | `~/timelink-home/projects/<PROJECT>`, same name, same `sources/` |
| Database | one MariaDB per **user** | one database per **project** (SQLite in the project, or PostgreSQL) |
| Identifications | MariaDB tables, exported to `.cli` | in the project database, brought over from the files and from the database |
| Users | MariaDB, `users/<USER>` | a users database in the new home; MHK passwords keep working |
| Translator | the MHK Kleio server | a Timelink Kleio server, a newer translator (§9.6) |
| Agents | — | the `timelink-mcp` server, with tools to search, translate and import |

The migration copies; it changes nothing in the mhk-home. MHK keeps working
from here for as long as it is wanted.

### 9.2 Prerequisites

- Python 3.10 or later, Docker running, and MHK running on this machine:
  the migration reads the MHK database (port 3307) to check the
  identifications.
- timelink-py, in a virtual environment kept **outside** the mhk-home:

```bash
python3 -m venv ~/venvs/timelink
~/venvs/timelink/bin/pip install -U pip "timelink[mcp]"
~/venvs/timelink/bin/timelink --help
~/venvs/timelink/bin/timelink mhk version     # should find this home through ~/.mhk
```

The release must have the migration of the identifications: `timelink migrate
mhk --help` lists `--missing-identifications`.

### 9.3 Prepare

1. In the MHK web application, each user exports their identifications for
   each project (*Export identifications*). Recent exports make the migration
   simpler; without them nothing is lost while the MHK database is reachable
   (§9.5).
2. `mhk db dump`, for a backup.
3. A dry run shows the plan, per project: the identification files it has,
   where each one says it comes from, and what will be done with them.

```bash
timelink migrate mhk --from ~/mhk-home --to ~/timelink-home --dry-run
```

### 9.4 Run

```bash
timelink migrate mhk --from ~/mhk-home --to ~/timelink-home
```

For each project the migration creates `~/timelink-home/projects/<PROJECT>`,
copies the Kleio sources, the structures, the identification files, the
notebooks and the inferences (`--with-extras` adds `extras/`, `etc/`,
`mappings/`), starts a Timelink Kleio server on the new home (the first run
downloads its image), translates and imports the sources, then imports the
identification files. It then compares the result with the MHK database.
Finally it moves the users. It can be run for some projects only (`--projects
a,b`) and run again: a project already migrated is kept as it is, the
notebooks and inferences it has not yet are brought over (none there is
overwritten), and only what an earlier run left out is imported. The command
waits for the translations however long they take; a file the Kleio server
gave up on, or whose import raised, is reported with its first error.

The migrated projects are registered in the machine registry
`~/.timelink/projects.json` under the names of the MHK projects. Where a
name is registered for the project's folder in this mhk-home — the MHK
project, as Timelink tools registered it — that entry is renamed
`mhk-<PROJECT>` and keeps pointing at the mhk-home's folder: after the
migration `china-coimbra` is the migrated project and `mhk-china-coimbra`
the old folder. A name registered for a folder outside the mhk-home is
left as it is: the project migrates and is not registered, and the report
says so. The dry run lists what the registry has under each name.

| Option | Effect |
|---|---|
| `--dry-run` | show the plan, change nothing |
| `--projects a,b` | only these projects |
| `--registry none` | leave the registry alone: register nothing, rename no entry |
| `--registry FILE` | the same in another registry file |
| `--missing-identifications add-missing` \| `replace` | import straight away what the files left behind (§9.5) |
| `--links-from exports` | import the identification files without comparing with the database |
| `--links-from none` | import no identification file |
| `--with-extras` | also copy the extras of each project: `extras/`, `etc/`, `mappings/` (`notebooks/` and `inferences/` are always copied) |
| `--skip-users`, `--skip-rebuild` | skip the users; copy without translating and importing |
| `--db-type postgres` | PostgreSQL instead of SQLite for the new databases |

### 9.5 The report and the offer

The report gives, per project, the counts of sources and identification files
imported and lists the files that were not (with the reason), then the
comparison with the MHK database for each user:

```
sources: 11 files, 7 imported complete; 0 to translate, 4 translated with errors, 1 not imported, ...
identification files: 1 file, all imported
entities: 14058  persons: 2776  rentities: 407  links: 1546
identifications in MHK database commersb, user commersb: real entities 407/407, links 1546/1752 imported
```

When the MHK database holds identifications that the files did not bring
over, the migration says which and prints an **offer** with two commands:

- `--missing-identifications add-missing` creates only the real entities and
  links that are missing;
- `--missing-identifications replace` does that and overwrites the real
  entities, and the links that came from an identification file, with the
  values of the MHK database. Links made by hand or declared in the sources
  are never touched. Nothing is deleted.

Both are the same command run again for that project. Run from a terminal,
the command asks whether to import at once. `replace` changes existing
identifications: the user's choice.

Links to occurrences that are not in the new database cannot be imported;
the report counts them and says how many are missing from MHK's own entity
table (dangling there as well). The others MHK still lists but the sources
no longer hold: either a source that did not translate (fix its errors
first), or an id that changed after MHK loaded it. Nothing to import there.

An export says in its header which MHK database and user it was generated
from. In an old home that is often a database, or a user, that no longer
exists: the dry run points the file out (`not a database and user of this
project`), and the offer then says so too. What such a file holds is not
what the current database holds — the same real entities, linked to other
occurrences — so a count like `links 0/1405` is not a failure of the
import: `add-missing` brings the links of the current database in beside
those of the file, under its own user.

### 9.6 After the migration

- `~/timelink-home/projects/<PROJECT>/` has `sources/` (the Kleio files, not
  the translation byproducts), `structures/`, `identifications/`,
  `database/sqlite/<PROJECT>.sqlite`. It is not a git repository: the
  history stays in the mhk-home's repositories. Version control there is a
  new `git init`, or a clone of the project's repository.
- The users are in `~/timelink-home/system/database/sqlite/`; their MHK
  passwords work in Timelink.
- The Timelink translator is newer than the MHK one and stricter. Sources
  that translated cleanly in MHK can get errors, typically dates: a range
  written `1337-1411` must take one of the forms the report names
  (`YYYYMMDD`, `YYYY-MM-DD`, `FROM_DATE:UNTIL_DATE`, `>DATE`, `<DATE`). The
  migration imports what is valid in a file and reports the errors; correcting
  them is work in the **Timelink copy** of the sources.
- To work there with an agent, point the MCP server at the new home:
  `TIMELINK_MCP_HOME=~/timelink-home timelink-mcp`. The MCP server does not
  read MariaDB: to search MHK data with it, migrate first.
- `timelink project list` shows the registered projects: the migrated
  ones under their names, the MHK folders as `mhk-<PROJECT>` where they
  were registered.

### 9.7 For an agent

- Run the dry run first and show the plan. Run the migration itself when the
  user asks for it.
- Never try it on the real homes. For an experiment use two scratch folders
  (`--from` can be the real home, which is only read; `--to` a temporary
  one) and `--registry none`.
- The migrated project keeps the name of the MHK project. When the
  machine registry `~/.timelink/projects.json` has that name for the
  project's folder in the mhk-home, the entry becomes `mhk-<PROJECT>` and
  still points there; the dry run shows it beforehand. Tell the user that
  the plain name now means the migrated project. A name registered for a
  folder that is not in the mhk-home is not touched: the project migrates
  and stays out of the registry. Tell the user; `timelink project add`
  registers it when the other entry is removed.
- Show the whole report: the files with problems matter as much as the
  counts.
- When the offer appears, show its message and both commands, and let the
  user choose the mode.

## 10. Differences between installations

- The home is not always `~/mhk-home` (`~/.mhk` says), and on Windows paths
  differ.
- Older homes run MySQL instead of MariaDB, and may lack `.mhk-home` or
  `.mhk-home-manager-init`.
- `caddy` and `portainer` exist only where they were enabled; the web
  application may be stopped while the Kleio server runs.
- Kleio server versions differ; so does the place the translator records as
  the structure used (§5).
- Manager versions differ. §4 was read from manager 5 build 2235 with its
  later change for deploy keys. A home updated from the manager image has
  the same manager without that change: `mhk sources clone` takes a token
  there (`mhk sources clone URL TOKEN DIR`) and prints it, and there are no
  deploy keys, so the `mhk sources` commands reach a private remote only with
  the credentials stored in the repository. `mhk sources --help` says which.
- Some projects are not under git; some are submodules of another project.
- Per-user automation (§7) may be on or off for each user.
