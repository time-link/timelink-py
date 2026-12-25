.. highlight:: shell

============
Installation
============


Stable release
--------------

To install Timelink Python package, run this command in your terminal:

.. code-block:: console

    $ pip install timelink

This is the preferred method to install Timelink Python package, as it will always install the most recent stable release.

If you don't have `pip`_ installed, this `Python installation guide`_ can guide
you through the process.

.. _pip: https://pip.pypa.io
.. _Python installation guide: http://docs.python-guide.org/en/latest/starting/installation/


Updating
--------

To know which version is installed, and whether a newer one is on PyPI:

.. code-block:: console

    $ timelink version --check

To upgrade an installation made with ``pip install timelink``, in the
same Python environment:

.. code-block:: console

    $ timelink update

It runs ``pip install --upgrade timelink`` with the Python of that
installation, keeping the extras that are installed (``timelink[mcp]``,
``timelink[web]``), and says what else the new version can call for:
starting the web application again, upgrading the databases to a changed
schema. A checkout installed with ``pip install -e`` is refused: it is
updated through its checkout (``git pull``, then ``pip install -e .``
there), since the upgrade would replace it with the release.

At a terminal, a command run by a release that PyPI has left behind ends
with a notice:

.. code-block:: console

    A new version of timelink is available: 1.4.1 (installed: 1.4.0)
    Run `timelink update` to upgrade.

PyPI is asked for that at most once a week; its answer is kept in
``~/.timelink/version-check.json``. Nothing is asked, and nothing is
printed, when standard error is not a terminal (scripts, agents), on
continuous integration servers (``CI``, ``GITHUB_ACTIONS`` or
``TRAVIS`` set), for a checkout install, or when
``TIMELINK_NO_VERSION_CHECK`` is set to ``1``.


From sources
------------

The sources for Timelink Python package can be downloaded from the `Github repo`_.

You can either clone the public repository:

.. code-block:: console

    $ git clone git://github.com/time-link/timelink-py

Or download the `tarball`_:

.. code-block:: console

    $ curl -OJL https://github.com/time-link/timelink-py/tarball/master

Once you have a copy of the source, you can install it with:

.. code-block:: console

    $ pip install .


.. _Github repo: https://github.com/time-link/timelink-py
.. _tarball: https://github.com/time-link/timelink-py/tarball/master
