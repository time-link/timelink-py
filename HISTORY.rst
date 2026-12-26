=======
History
=======

1.5.1 (2026-12-26)
------------------

**Bug fixes:**

* ``timelink migrate mhk`` waits for the translations of a project
  however long they take. The wait used to end after ten minutes: a
  project of 178 files was left with 137 of them out of the database.
  The wait also asked for the whole batch a second time when the server
  had not picked up the first file within fifteen seconds, so that
  everything was translated twice; a translation that never started is
  asked for again only when the server has been quiet for a minute.
* Running the command again finishes what an earlier run left out: the
  sources never imported, and the identification files imported before
  all the sources were in. A source changed in the Timelink copy since
  is left alone.
* The notebooks and the inferences of each MHK project are copied. They
  were left out unless ``--with-extras`` was given, which now adds only
  the extras (``extras``, ``etc``, ``mappings``). A project migrated
  before gets them on the next run: the files it has not yet are
  brought over, none there is overwritten.
* The report says when the Kleio server gave up on a file, with its
  first error (the server stops after some ten errors, and the rest of
  the file is lost), and when the import of a file raised, with the
  exception. Before, the first was "translated with errors" and the
  second "not imported".
* Identification files that failed on a real person declared in a file
  imported after them are imported again once all are in.
* ``find_free_port`` takes as free a port that a Kleio server that
  stopped left in TIME_WAIT. On Linux the proxy of Docker closes the
  connections of the host, so every server leaves its port taken for a
  minute for a plain bind: servers started in quick succession (the
  test suite on CI) ran out of the range 8088-8099.
* An import keeps the name of the persons, their sex and the type of
  the attributes whatever element classes other code left alive. The
  classes of the elements ``nome``, ``sexo``, ``tipo`` are made when a
  group declares them as synonyms and live until the garbage collector
  runs; a group built in Python after that (as the tests of the groups
  do) got classes of the same names that stand for nothing else, and
  an import made while they were alive lost those values (the tests of
  the MCP server failed so on CI, at times).

**Other changes:**

* ``update_from_sources`` takes ``max_wait`` (None: no limit of time)
  and ``skip_updated``, and returns the files it imported and those
  whose import raised.

1.5.0 (2026-12-25)
-------------------

**New features:**

* MHK home migration: ``timelink migrate mhk`` moves a legacy MHK home
  to a Timelink multi-project home. Each project under ``sources/`` is
  scaffolded under ``projects/`` with its Kleio sources and structures,
  its database is rebuilt from the sources with the Kleio server, and
  the identification files are imported after the sources; the result
  is compared with the MHK database, whose identifications the files
  did not bring over can be imported with
  ``--missing-identifications add-missing|replace``. Users are
  migrated with their password hashes, which keep working. In the
  project registry the migrated project takes the name of the MHK
  project, and the entry of the MHK folder is renamed ``mhk-<name>``.
  ``--dry-run`` reports the plan and changes nothing, including where
  each identification file comes from.
* ``timelink version`` and ``timelink update``: the version installed,
  where it was installed from and the Kleio server image it pins; and
  the upgrade of an installation made with ``pip install timelink``
  (``--check``, ``--dry-run``, ``--extras``). At a terminal, a command
  run by a release that PyPI has left behind ends with a notice of the
  new version; PyPI is asked at most once a week, and
  ``TIMELINK_NO_VERSION_CHECK`` switches the notice off.
* MCP server: ``scan_mhk_home``, a read-only tool saying what migrating
  an MHK home would do; a guide for agents in four topics (the
  ``timelink_guide`` tool and ``timelink://guide/<topic>``), with
  identity and act tools; an empty result carries a note on what was
  checked and what to try next.

**Bug fixes:**

* Identifications survive the reimport of a source, and a cross-file
  ``same_as`` no longer depends on the order of the import: a missing
  target is a warning, and the relation waits for it (#115). A file
  whose import did not complete is reported as needing import, whatever
  its path.
* ``REntity``: a requested id wins in ``make_real`` and in merges; an
  absent status defaults to ``N``; merges follow the strength of the
  status, not the alphabet of its values; ``generate_id`` probes the id
  that will be stored, and generated ids have no hyphen; ``same_as`` on
  two occurrences already linked raises ``RealEntityIdChangeError``
  instead of crashing.
* ``Attribute.to_markdown`` and ``Object.to_kleio`` could not be
  reached, because of typos in their names.
* Project discovery expands ``~`` in its roots.
* A source with a decomposed accent in its file name (macOS) is
  imported; ``_wait_for_translations`` asks again for a translation
  that never started, instead of waiting for the whole timeout.
* ``get_latest_version`` waits ten seconds for PyPI at most, and
  returns None when it cannot be reached.

**Other changes:**

* The test suite no longer writes into the project registry of the
  developer.
* ``docs/mhk-home/AGENTS.md``: a guide for agents working in an MHK
  home (structure, the ``mhk`` command, the migration).
* Web migration: decisions D5–D7 recorded (search native to the
  database, public access, ownership of the links); roadmap and handoff
  documents refreshed.
* ``packaging`` is a dependency of the package; "Updating" section in
  the installation doc.

1.4.0 (2026-12-01)
-------------------

**New features:**

* Machine project registry: research projects scattered anywhere on the
  disk are registered once in ``~/.timelink/projects.json`` and become
  visible to every timelink consumer. Managed with ``timelink project
  add | remove | list`` or ``register_project`` /
  ``unregister_project`` in ``timelink.api.projects``;
  ``TimelinkNotebook`` auto-registers the project it opens (temp and
  test-fixture paths are skipped; ``TIMELINK_AUTO_REGISTER=0``
  disables it).
* MCP server: the database index unions the registry
  (``TIMELINK_MCP_REGISTRY``), so registered projects are reachable by
  their registered ``project/name`` from any configured home — no
  per-tool parameter. ``list_projects`` entries carry ``source:
  home|registry``; the update pipeline stays scoped to the configured
  home's Kleio server and raises with guidance for projects outside it.

**Other changes:**

* Contributing: local CI runs via ``act`` (the GitHub workflow uses
  pip + pytest, not tox); documents the port-5432 prerequisite. The
  Kleio test fixture picks a free port instead of a fixed one.

1.3.0 (2026-11-29)
-------------------

**New features:**

* Web interface overhaul: Solr-backed free-form search and indexing,
  overview / people / explore / sources / tables pages, project
  switching and management, per-user identification browser with
  unlink (linking page), real-entity pages, activity log and admin
  interface.
* Project scaffolding: ``create_project()`` and ``timelink create
  local`` for new projects; ``upgrade_project()`` and ``timelink
  create upgrade`` for existing ones.
* ``timelink.pandas.attribute_types`` and the ``attribute_types`` MCP
  tool (19 tools now): the attribute types present in a database with
  entity counts, distinct value counts and date ranges — the missing
  first step of the attribute-values-before-search pattern.

**Bug fixes:**

* Empty query results in ``attribute_values``,
  ``entities_with_attribute`` and ``group_attributes`` no longer
  produce a phantom all-NaN row (or raise ``TypeError``): empty is a
  truly empty DataFrame.

**Security:**

* Upgraded nicegui 2.24.2 → 3.18.0, clearing all open Dependabot
  security alerts.
* Web app secrets are configurable (no hardcoded credentials), raw SQL
  console is gated to admin users, argon2 password hashing.

**Improvements:**

* starlette-admin migrated to the 1.x API (pinned 1.0.3), optional on
  Python 3.10 (required >= 3.11).
* CI installs the web stack, selenium and pytest-asyncio in the test
  job; flaky Kleio-server import tests hardened with retries.

1.2.0 (2026-10-04)
-------------------

**New features:**

* Timelink MCP server (``timelink[mcp]`` extra, ``timelink-mcp`` entry
  point): 18 tools over FastMCP/stdio for agents — discovery
  (``list_projects``, ``list_databases``, ``db_info``, ``db_schema``),
  attribute and name search, relations, and the split Kleio update
  pipeline (translate → wait → import) with per-file translation and
  import reports. Packaged database-structure reference served as the
  ``timelink://schema/{database}`` resource.
* Structural project discovery in the package:
  ``timelink.api.projects.get_timelink_projects`` detects projects by
  layout (``.timelink-project`` marker, or ``database/``,
  ``structures/`` or ``sources/`` child; ``.timelink-home`` marks a
  multi-project home), covering all four documented home layouts —
  including projects whose sources were never imported and
  git-submodule subprojects.

**Improvements:**

* ``TimelinkWebApp.get_project_dirs`` now uses the structural project
  discovery, gaining the legacy MHK ``sources/<project>`` layout and
  skipping directories that are not projects.

**Testing:**

* The session Kleio server test fixture sets ``kleio_idle_timeout=3600``:
  with the default 900 s the server self-terminated during the full
  suite (~20 min) and late consumers failed with connection errors.

1.1.33 (2026-02-27)
-------------------

**Bug fixes:**

* Fixed Bokeh deprecation warning in network drawing by replacing deprecated
  ``Circle`` glyph with ``Scatter`` marker (fixes compatibility with Bokeh 3.0+).

**Improvements:**

* Improved Kleio server version detection to handle development builds
  that don't follow standard version format.

**Code quality:**

* Applied Black formatter and organized imports following PEP 8 guidelines
  in ``kleio_handler.py`` and other modules.
* Fixed various linting issues and improved code consistency.

**Testing:**

* Improved test cleanup and isolation.
* Updated test data and Kleio structure files.
* Enhanced test coverage for network functions.


1.1.32 (2026-02-08)
-------------------

**Database views improvements (fixes issue #88):**

* Updated ``nattributes`` view to include all named entities (persons, objects, geoentities)
  instead of just persons, enabling attribute queries across all entity types.
* Added ``groupname``, ``pom_class``, and ``eobs`` columns to the ``nattributes`` view.
* Fixed view creation order to ensure ``named_entities`` view is created before
  dependent views to prevent dependency errors.
* Updated ``named_entities`` view to include ``obs`` column from all entity tables.

**Dependencies:**

* Added ``networkx>=3.0.0`` to main project dependencies.
* Synchronized and updated all dependencies between ``pyproject.toml`` and ``requirements.txt``.
* Updated various dependency versions with security and bug fixes.

**Testing and build:**

* Improved test cleanup and isolation.
* Updated test data and notebooks.
* Fixed Makefile and project configuration files.

1.1.31 (2026-01-31)
-------------------

** Fixes issue 89 **


1.1.30 (2026-01-24)
-------------------

**Configuration improvements:**

* Completed migration to pyproject.toml for all packaging configuration.
* Updated bump2version configuration to work with pyproject.toml.

**Database bug fixes and improvements:**

* Fixed multiple session leaks in database operations.
* Fixed bug in database.select() that prevented DataFrame materialization when as_dataframe=True.
* Fixed bug in database.describe() causing errors during database inspection.
* Fixed bug in database.get_table() and database.get_model() failing to retrieve correct metadata.
* Fixed bug in database_query.py select() to ensure proper session lifecycle and DataFrame returns.
* Ensured query results are materialized inside session context to prevent connection errors.
* Re-exported TimelinkDatabaseSchema and is_valid_postgres_db_name in database.py for public API.
* Added missing get_postgres_container_user utility to timelink.database module.

**Testing:**

* Added test_select_with_session to cover Result object return path.
* Improved test coverage for database session handling.

**Code quality:**

* Applied black formatting to database_kleio.py.
* Fixed isinstance checks to use Select class instead of deprecated select function.
* Updated docstrings to reference current SQLAlchemy 2.0 API.

1.1.29 (2026-01-22)
-------------------

Broken, not released

1.1.28 (2026-01-22)
-------------------

**Bug fixes:**

* Fix bug with line numbers in timelink.pandas.entities_with_attribute()

**Documentation improvements:**

* Small fixes to documentation and docstrings

1.1.27 (2026-01-15)
-------------------

**Code style and quality improvements:**

* Applied Black code formatter with 120 character line length across the entire codebase
* Reorganized imports following PEP 8 guidelines (standard library → third-party → local)
* Consolidated imports from the same modules for better maintainability
* Standardized string quotes to double quotes throughout
* Fixed various linting issues and improved code quality
* Added Python 3.12 to testing matrix

**Documentation improvements:**

* Updated and regenerated Sphinx API documentation with latest code
* Fixed documentation build warnings and improved Sphinx configuration
* Added comprehensive documentation for linter (flake8) and formatter (Black) configuration
* Fixed critical issue where documentation wasn't showing the latest code versions
* Added git worktree workflow instructions (see CLAUDE.md)
* Updated branch management guidelines

**Type hints and typing improvements:**

* Improved type hints for better Pylance/VSCode compliance
* Fixed return types and typing expressions throughout codebase
* Enhanced type safety and IDE support

**Network functionality:**

* Fixed network generation and drawing issues (work in progress)
* Added comprehensive tests for network functions
* Improved session handling for network operations

**Database improvements:**

* Improved drop_db() function
* Enhanced session handling throughout the codebase
* Fixed DetachedInstanceError issues in database operations
* Fixed UTC current date and time handling

**Testing:**

* Updated test data and notebooks to work with latest changes
* Added comprehensive testing for Python 3.12 compatibility
* Expanded test coverage for various components

**Development workflow:**

* Migrated continuous integration from Travis CI to GitHub Actions
* Added Python 3.12 to tox test matrix
* Enhanced Kleio-server Docker container integration in CI
* Added local CI testing support with act tool
* Removed notebook tests for better CI performance
* Updated VSCode workspace configuration for better development experience
* Improved project template layouts
* Updated requirements and dependencies

**Bug fixes:**

* Fixed return type of REntity.same_as()
* Fixed usage of deprecated datetime.utcnow()
* Fixed DetachedInstanceError in database operations
* Fixed view usage in web database overview notebooks
* Fixed nfunctions view bug
* Fixed various UTC date and time handling issues
* Improved find_kleio_home() and utility functions

**Other:**

* Enhanced project template layouts
* Improved various docstrings and documentation
* Multiple test file updates and improvements

1.1.26 (2025-05-27)
-------------------

- Fixes bug in processing of comments and original wording in pandas.entities_with_attribute()
- Fixes TimelinkDatabase.pperson when no session is provided

1.1.25 (2025-04-06)
-------------------

- Fixes the multiple database access issue when running tests in a single session.
- Improves date formatting of timelink flexible dates
- Fixes issues in base mappings
- Add parameter to TimelinkDatabase to drop database if it exists, before creating new

1.1.24 (2025-03-16)
-------------------

- Tries to fix test errors when tests are run in a single session
  (as in pytest). This cannot be fixed and is related to behaviour
  of sqlalchemy when acessing multiple database with the same
  metadata, that is dynamically changed by addind new dynamic classes
  and tables. The solution is to run tests in separate sessions to
  check for tests. A new target make test-loop run each test file
  separetly to check for real errors.
- While this is not fixed deploy via Travis does not work. Use make release.

1.1.23 (2025-03-16)
-------------------

- Fixes some issues with the rendering of dates in kleio outputs
- Improves handling of extra_info in Entities
- Improves metadata handling when acessing multiple databases

1.1.21 (2025-03-15)
-------------------

- Fixes issue 67

1.1.19 (2025-03-14)
-------------------

- Extends extra_info content in Entities.

    - Now extra_info
      retains some of the SOM-POM Mapping information present in
      the import file. Extra_info is a dictionary with keys equal
      to the column names of the Entity (and the columns of its
      specialization tables). For each column there is a dictionary
      containing the Kleio element name that produced the information,
      the kleio element class, the Entity attribute name (which can be
      different from the name of the column, and the Entity column class.
      This allows for implementation of the to_kleio() method with
      results closer to the original source.
- Various fixes and improvements.
    - Better introspection methods in Entity class.
    - Better handling of database views.
    - Add force parameter to TimelinkDatabase.update_from_sources
    - Improved error handling in database operations, avoiding dangling
      sessions and locked tables.
    - Improved KGroup.get_element_by_name_or_class(element_spec) which is the
      way to extract from an imported group the data for a specific attribute
      in an ORM model.
    - Improve quoting of values with special characters when rendering kleio
      from database content.
    - Better usage of extra_info information when generating dataframes in the
      pandas module, namely using the name of the attribute instead of the name
      of the column in the database, when naming dataframe columns.
    - Improve Makefile, add profile command.

1.1.18 (2025-02-04)
-------------------

- Fix rendering of dates in kleio outputs
- More improvment to migration of old databases.
- Add database version to information on TimelinkNotebook
- Various bug fixes.

1.1.17 (2025-01-20)
-------------------

- Improve migration of old databases
- Various improvments in unit tests

1.1.16 (2025-01-08)
-------------------

- Adds comment and original wording to entities_with_attribute
- Fixes problem with alembic and logging.
- Improves view generation across database migrations
- Improves testing fixtures


1.1.15 (2024-12-17)
-------------------

Implements real-entities (#21)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

This is a major refactor of the code, including changes to database structure
and the way data is imported. The main changes are:

1. Entities now register the source of the data.
   This was necessary to detect easily cross source references,
   such as xsame_as that link occurrences in different
   sources refering to the same entity.
2. Migrations with Alembic are now used to update the database
   schema. This is a major change, and it is still experimental.
   From this version onwards changes to the database are handled
   through Alembic and authomatically
   triggered when a Timelink database is opened
   with TimelinkDatabase() class.
3. The import process was refactored to save the context of
   cross source references, and restoring them after reimport.
   `See this note <https://time-link.github.io/timelink-docs/D_Updating_sources_in_the_database/D.1%20Processing_new_versions_of_source_transcriptions/>`_
4. Improvements to to_kleio() rendering, taking into account
   `extra_info` with comments and original wording.

1.1.14 (2024-09-23)
-------------------

* Add model for RealEntiy, imports Real Entities (sameas and authority records).
          #22, #21 (only Real Entities)
* Improve rendering of extra_info in Kleio
* Removes Kleio-home from path when storing Kleio files #20
* Fixes problem with checking length of content for numeric fields #54
* Implements #53 facilitates access to ORM models using group names.


1.1.13 (2024-09-07)
-------------------

* Improves import when tables duplicate columns of super class table, bug fixes.
* Fixes issue #49: now import propagates data to higher levels in table hierarchy, even if the data is not mapped in the lower levels.
* Fixes #44: get_person and get_entity now accept db and session as parameters
* Improves rendering of automatic ids.

1.1.12 (2024-09-05)
-------------------

* Fixes issue #48: now import propagates data to higher levels in table
    hierarchy, even if the data is not mapped in the lower levels.

1.1.11 (2024-07-7)
------------------

* Implements Issue43 (adds groupname filtering to attribute_values)
* Fixes bug in pandas.styles due to deprecation of matplotlib.cm
* Fix a problem with the release process.

1.1.10 (2024-05-19)
-------------------

* Fix a bug in entities_with_attribute() filter_by parameter handling.

1.1.9 (2024-05-03)
------------------

* fix bug with to_kleio() in models (bad identation)


1.1.8 (2024-05-02)
------------------

* Fix bug with export_to_kleio()
* Several minor bug fixes

1.1.7 (2024-04-28)
------------------

* Adds new eattributes views to easily access line, level, groupname of attributes
* pandas.entities_with_attribute returns attribute type,line,level and obs.
* Adds reference requirements.txt file to notebook tests
* Adds TimelinkDatabase.export_as_kleio(ids,filename

1.1.6 (2024-04-24)
------------------

Fixes regression in 1.1.5.

1.1.5 (2024-04-24)
------------------
* Comments and original wording are now stored
  in the "obs" field of entities, preceeded by
  "extra_info:".

* If obs field contained explicit observations,
  these are preserved, and "extra_info:" is appended.

* A new method in the Entity class, get_extra_info()
  fetches the extra info as a dictionnary.

* Partially implements issue #9.

1.1.4 (2024-03-16)
------------------

Skips long imports in Travis CI

1.1.3 (2024-03-16)
------------------

Fixes a bug in update_from_sources() when import_with_errors was choosen


1.1.2 (2024-02-27)
------------------

Bug fixes #16 #24 #28

1.1.1 (2024-02-26)
------------------

* Includes basic templates, better integration with Travis CI

1.0.5 (2024-02-07)
------------------

* Fix minor bugs, better interaction with Docker and Jupyter notebooks.

1.0.4 (2024-02-06)
------------------

* Improved notebook integration, new tutorial and receipts notebooks in progress.

1.0.3 (2024-02-01)
------------------

* Use new deployment method with Travis

1.0.1 (2024-01-31)
------------------

* Fix travis build

1.0.0 (2024-01-30)
------------------

First release with Jupyter notebooks integration.

0.3.10 (2022-06-07)
-------------------
* Fix to_kleio() in models: now generates quotes and
  triple quotes when necessary.

0.3.9 (2022-05-26)
------------------
*  Fix missing import in kleio.groups

0.3.8 (2022-03-28)
------------------
* Fix bug with Session import in mhk.models.db

0.3.3 to 0.3.7 (2022-03-27)
---------------------------
* Fix build on travis with auto deployment

0.3.2 (2022-03-27)
------------------
* Fixes bug in package descrition preventing release in Pypi.

0.3.1 (2022-03-25)
------------------
* All core ORM models for MHK databases
* Dynamic generation of ORM models from XML
  files produced by the Kleio translator.
* Python definition of Kleio groups allows synonyms to be defined for
  localized elements.
* Import from XML file to MHK database
* CLI interface refactored with `Typer`
* Improved documentation

Developement related changes

* `black` can be used to format code
* More and better tests, handling of MHK
  installation or lack of in CI tests

0.3.0 (2022-03-05)
------------------
* Fixes bugs related to mapping legacy MHK databases

0.2.9 (2021-09-30)
------------------
* Update requirements and docs

0.2.10 (2022-03-30)
-------------------
* Adds indexes to models
* Added sqlite test db
* Better testing, travis integration improved
* Replaced click with typer in cli interface

0.2.9 (2021-09-30)
-------------------
* Update documentation.

0.2.8 (2021-09-30)
------------------

* Add to_json() method to KGroup, enabling Kleio to JSon serialization.

0.2.7 (2021-08-29)
------------------

* Auto build on Travis, with release to pypi
* Skeleton docs on readthedocs

0.1.0 (2021-07-09)
------------------

* First release on PyPI.

