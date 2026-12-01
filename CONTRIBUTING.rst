.. highlight:: shell

############
Contributing
############

Contributions are welcome, and they are greatly appreciated! Every little bit
helps, and credit will always be given.

You can contribute in many ways:

**********************
Types of Contributions
**********************

Report Bugs
===========

Report bugs at https://github.com/time-link/timelink-py/issues.

If you are reporting a bug, please include:

* Your operating system name and version.
* Any details about your local setup that might be helpful in troubleshooting.
* Detailed steps to reproduce the bug.

Fix Bugs
========

Look through the GitHub issues for bugs. Anything tagged with "bug" and "help
wanted" is open to whoever wants to implement it.

Implement Features
==================

Look through the GitHub issues for features. Anything tagged with "enhancement"
and "help wanted" is open to whoever wants to implement it.

Write Documentation
===================

Timelink Python package could always use more documentation, whether as part of the
official Timelink Python package docs, in docstrings, or even on the web in blog posts,
articles, and such.

Submit Feedback
===============

The best way to send feedback is to file an issue at https://github.com/time-link/timelink-py/issues.

If you are proposing a feature:

* Explain in detail how it would work.
* Keep the scope as narrow as possible, to make it easier to implement.
* Remember that this is a volunteer-driven project, and that contributions
  are welcome :)

************
Get Started!
************

Ready to contribute? Here's how to set up `timelink-py` for local development.

1. Fork the `timelink-py` repo on GitHub.
2. Clone your fork locally::

    $ git clone git@github.com:your_name_here/timelink-py.git

3. Install your local copy into a virtualenv. Assuming you have virtualenvwrapper installed, this is how you set up your fork for local development::

    $ mkvirtualenv timelink
    $ cd timelink/
    $ pip install -e .

   To work on the web application (``timelink.web``) or run its tests,
   install the web extra as well::

    $ pip install -e ".[web]"

   Many tests also need a running Docker daemon: the Kleio server used
   for translations runs in ``timelinkserver/kleio-server`` containers and
   the PostgreSQL tests start a ``postgres`` container. Without Docker,
   those tests are skipped or fail; the web test suite is skipped
   automatically when the web extra is not installed.

4. Create a branch for local development::

    $ git checkout -b name-of-your-bugfix-or-feature

   Now you can make your changes locally.

5. When you're done making changes, check that your changes pass flake8 and the
   tests, including testing other Python versions with tox::

    $ flake8 timelink tests
    $ pytest
    $ tox

   To get flake8 and tox, just pip install them into your virtualenv.

6. Commit your changes and push your branch to GitHub::

    $ git add .
    $ git commit -m "Your detailed description of your changes."
    $ git push origin name-of-your-bugfix-or-feature

   If the changes were made by an AI coding agent, tag the commit as
   described in `Commits by AI coding agents`_ below.

7. Submit a pull request through the GitHub website.

*******************************
Branch Management Conventions
*******************************

To maintain a clean and organized repository, we follow these branch management conventions:

Branch Naming
=============

Use descriptive names with the following prefixes:

* ``feature/``: For new features or enhancements (e.g., ``feature/webapp-refactor``, ``feature/entity-export``)
* ``bugfix/`` or ``fix/``: For bug fixes (e.g., ``fix/issue-42``, ``bugfix/database-connection``)
* ``hotfix/``: For urgent fixes to production code (e.g., ``hotfix/security-patch``)
* ``release/``: For preparing code releases (e.g., ``release/v1.2.0``)
* ``chore/``: For maintenance tasks (e.g., ``chore/update-dependencies``)

Branch Strategy
===============

* **main**: The main branch contains production-ready code. Direct pushes to this branch are prohibited and require a pull request with at least one approval.
* **Feature branches**: Created from and merged back to main for implementing new features.
* **Release branches**: Created when preparing for a new release to allow final testing and bug fixes while development continues on main.
* **Hotfix branches**: Created from main to quickly address critical production issues.

Branch Management Guidelines
============================

* Create feature branches from the latest ``main`` branch.
* Keep feature branches up-to-date with ``main`` by rebasing regularly or merging ``main`` into your feature branch.
* Delete feature branches after they have been successfully merged to keep the repository clean.
* Ensure your branch contains only relevant changes for the specific feature or fix.
* Use descriptive names that clearly indicate the purpose of the branch.

Example Workflow
================

1. Create a feature branch from ``main``::

    $ git checkout main
    $ git pull origin main
    $ git checkout -b feature/my-new-feature

2. Develop and commit your changes to the feature branch.

3. Before submitting a pull request, rebase with the latest ``main``::

    $ git checkout main
    $ git pull origin main
    $ git checkout feature/my-new-feature
    $ git rebase main

4. Push the branch and create a pull request.

5. After the pull request is merged, delete the feature branch::

    $ git push origin --delete feature/my-new-feature

*******************************
Commits by AI coding agents
*******************************

Commits made by AI coding agents (Copilot, Claude Code, ZCode, Cursor,
etc.) must be distinguishable from human commits.

* Every commit created by an AI coding agent must append a
  ``Co-authored-by`` trailer identifying the agent **and the model**
  that produced the change, in the standard trailer format::

    Co-authored-by: <agent name> (<model name>) <agent@example.com>

  For example::

    Co-authored-by: ZCode Agent (GLM-5.3) <zcode-agent@localhost>
    Co-authored-by: GitHub Copilot (GPT-4.1) <copilot@github.com>

* Do not change ``user.name`` / ``user.email`` to attribute commits to
  the agent: commit authorship stays with the repository owner, and the
  agent attribution lives in the trailer only.

* Find agent commits with::

    $ git log --grep="Co-authored-by"

***********************
Pull Request Guidelines
***********************

Before you submit a pull request, check that it meets these guidelines:

1. The pull request should include tests.
2. If the pull request adds functionality, the docs should be updated. Put
   your new functionality into a function with a docstring, and add the
   feature to the list in README.rst.
3. The pull request should work for Python 3.10, 3.11, 3.12 and 3.13.
   Check https://github.com/time-link/timelink-py/actions
   and make sure that the tests pass for all supported Python versions —
   or run the CI jobs locally with ``act`` beforehand (see
   `Running the CI tests locally with act`_).

**********
Deploying
**********

A reminder for the maintainers on how to deploy.

Tool documentation
==================

The Timelink package used as a template the `cookiecutter-pypackage`.

Check the documentation at https://github.com/audreyfeldroy/cookiecutter-pypackage
on how to install various tools used.

Check the release procedure documentation at https://docs.github.com/en/actions/automating-builds-and-tests/building-and-testing-python

Requirements
============

Install development requirements with

.. code-block:: bash

   pip install -r requirements_dev.txt

Running the CI tests locally with act
=====================================

The GitHub Actions workflow (``.github/workflows/ci.yml``) does not use
tox: it installs the package with pip on a matrix of Python versions
and runs ``pytest --rootdir=tests`` with Docker-provided PostgreSQL and
Kleio servers. To reproduce that process exactly on your machine, use
`act <https://github.com/nektos/act>`_ (``brew install act``), which
runs the same workflow in a container:

.. code-block:: bash

   # one matrix version at a time (3.10–3.13, as in CI)
   act pull_request -W .github/workflows/ci.yml -j test --matrix python-version:3.10

   # the lint job
   act pull_request -W .github/workflows/ci.yml -j lint

Requirements and quirks:

* Docker must be running (the job itself starts PostgreSQL and Kleio
  containers on your Docker daemon).
* **Port 5432 must be free**: GitHub's runners stop the system
  PostgreSQL before testing; under act that step is skipped, so a
  local PostgreSQL container holding 5432 makes every postgres-backed
  test error out with "port is already allocated". Stop it first
  (``docker stop <your-postgres>``) — timelink recreates its own on
  demand.
* The first run pulls the job image plus ``postgres`` and the pinned
  Kleio server image (a few minutes and a few GB).
* On Apple Silicon act warns about container architecture; the run
  works without flags. Add ``--container-architecture linux/amd64``
  only if you hit architecture-specific failures.

The legacy ``tox.ini`` (``py310``–``py312`` via pyenv) is kept for
whoever has those interpreters configured, but it is not what CI runs;
``act`` is the faithful local equivalent.

Release process
===============

To release a new version:


tox --recreate


.. code-block:: bash

   make lint                        # check code style
   make test                        # run the local test suite
   make coverage                    # check test coverage
   make test-all                    # test on different versions of python
   make docs                        # update the documentation (add to HISTORY.rst first)
   git status                       # check if everything is commited
   bump2version [major|minor|patch] # update version
   git push
   git push --tags                  # will trigger GitHub Actions build and deploy

GitHub Actions will then deploy to PyPI if tests pass.

If GitHub Actions fails to deploy to PyPI:

* Check the GitHub Actions logs. Normally failures are due to tests that do not work in the CI environment.
  In that case the test can be skipped with the fixture @skip_on_github_actions or check for the GITHUB_ACTIONS environment variable.
  See tests/test_import_MHK.py for an example.

* Every push to GitHub Actions in the main branch will trigger a build, but only tagged commits will be
  deployed to PyPI. In order not to update the version number in the code, the last commit
  can be tagged with fix-ci and pushed to the repository. This will trigger a build and deployment
  to PyPI.

* Try "make release" locally.

  * Note that errors in package description in pyproject.toml or README.rst can prevent deployment to PyPI.
  * This happens mainly with markup problems in HISTORY.rst or invalid metadata.
  * See https://github.com/pypi/warehouse/issues/5890

"make release" will do `twine check dist/*` to check for errors.

Tips for maintaners
===================

Testing
-------

To run a subset of tests::

$ pytest tests/test_mhk_utilities.py

To run a subset of tests with tox::

$ tox -- tests/test_mhk_utilities.py

Tests related to the existence of a MHK installation

    Some tests are related to the existence of a MHK instalation on the same
    machine. The tests check for the existence of the file `.mhk` in the
    user home directory (~/.mhk).

    If MHK is installed rename ~/.mhk to run tests as if MHK is not present::

    $ mv ~/.mhk ~/.mhk_copy
    $ make test-all

    Once tests are run rename back to the original name::

    $ mv ~/.mhk_copy ~/.mhk
    $ make test-all

 We also use [nbval](https://nbval.readthedocs.io/en/latest/) to test the notebooks. To run the tests on the notebooks::

    $ py.test --nbval tests/timelink-home/projects/test-project/*

The make target "test" activates both code and notebook tests.
Currently the notebooks are not tested on different versions of Python (no tox integration)

Code style (lint)
-----------------

To pass code style check

    `flake8` is used for code-style check,  with  the `flake8-bugbear`
    extension for extra checks, and a line length of 120 chars.

    We recommend using `black <https://black.readthedocs.io/en/stable/index.html>`_
    to reformat your code so that it passes the flake8 checks.

    `flake8` settings in `setup.cfg` ensure compatibility with `black` code style.

    To format and check the code::

    $ black timelink
    $ make lint


Updating documention
--------------------

Generate documentation
^^^^^^^^^^^^^^^^^^^^^^

To generate updated documentation use ``make docs``.

The generation is available at https://timelink-py.readthedocs.io/


Reference for markup used
^^^^^^^^^^^^^^^^^^^^^^^^^

Documentation is written *ReadTheDocs*, using the *reStructeredText* format
and the *Sphinx* formatter.
See:

    - `A Guide for Authors <https://docs.readthedocs.io/en/stable/guides/authors.html>`_
    - `Quick reference <https://docutils.sourceforge.io/docs/user/rst/quickref.html>`_
    - `Complete reference <https://www.sphinx-doc.org/en/master/usage/restructuredtext/basics.html>`_

Documentation from docstrings
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

For docstrings in source code we use the Google style guide, which is more
legible during code editing than *ReStructured* text.

See:
    - `Examples of docstrings in Google style <https://www.sphinx-doc.org/en/master/usage/extensions/example_google.html#example-google>`_
    - `Google style for Python, see section 3.8 <https://google.github.io/styleguide/pyguide.html>`_

Source code docstring in the Google format will be automatically rendered by
``make docs``. For details on how the docstring will be integrated with the
rest of the documention see:

    - `Napoleon extension to Sphinx <https://www.sphinx-doc.org/en/master/usage/extensions/napoleon.html>`_

Getting a list of *target* for cross-ref
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

After doing ``make docs`` type:

    python -m sphinx.ext.intersphinx docs/_build/html/objects.inv


Using commits to document version history
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

List commits since the last version::

    $ git log $(git describe --tags --abbrev=0)..HEAD --oneline

or, for specific versions::

    $ git log v0.2.9..v0.3.0 --oneline




