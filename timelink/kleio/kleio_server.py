"""Interface to Kleio Server"""

import errno
import logging
import os
import re
import secrets
import socket
import time
import urllib.request
from time import sleep
from typing import List, Optional, Tuple

import docker
import requests
from jsonrpcclient import Error, Ok, parse, request

from .schemas import KleioFile, TokenInfo

# Kleio server image tag used when no explicit version is requested.
#
# Pinned to a known-good promoted build rather than "latest" so that a new
# kleio-server release cannot silently break timelink-py. Override per
# environment with the $KLEIO_VERSION env var, or per call by passing
# ``kleio_version=...`` to ``KleioServer.start``.
#
# See STACK.md at the repo root for the current verified-good combination of
# kleio-server / timelink-py / timelink-docs. Update this constant as part of
# a coordinated release (see RELEASE_CHECKLIST.md).
DEFAULT_KLEIO_VERSION = "12.9.588"


def get_default_kleio_version() -> str:
    """Resolve the Kleio image tag: ``$KLEIO_VERSION`` env, else ``DEFAULT_KLEIO_VERSION``."""
    return os.environ.get("KLEIO_VERSION") or DEFAULT_KLEIO_VERSION


class KleioServerException(Exception):
    pass


class KleioServerForbidenException(KleioServerException):
    """Corresponds to json_rpc error code -32006 or HTTP 403"""

    pass


class KleioServerDockerException(KleioServerException):
    """Problem with docker"""

    pass


class KleioServer:
    """This class interfaces to a Kleio server through its JSON-RPC api.
    It also provides convenience methods
    to start a server in Docker locally.

    This class is not intended to be instantiated directly.
    Use KleioServer.start() and KleioServer.attach() to create instances of KleioServer.

    Args:
        container (docker.models.containers.Container): runing kleio server container
        url (str): kleio server url if running in a different machine (container=None)
        token (str): kleio server token if running in a different machine (container=None)
        kleio_home (str): kleio server home directory. If None and container is not None,
                          then kleio_home is obtained from the container.

    **Main methods:**

        - start: Starts a kleio server in docker.
        - attach: Attach to an already running Kleio Server.
        - get_server: Return a running kleio server associated with a kleio_hom
        - is_server_running: Check if a kleio server is running in docker mapped to a given kleio home directory.
        - find_local_kleio_home: Find kleio home directory.
        - make_token: Get the kleio server token from environment or generate a new one if not set.
        - get_token: Get the running kleio server token.
        - get_kleio_home: Get the kleio server home directory.
        - get_container: Get the kleio server container.
        - get_logs: Get the logs of the kleio server container.
        - get_url: Get the kleio server url.
        - call: Basic call to kleio server API.
        - stop: Stop the kleio server container.
        - invalidate_user: Invalidate a user.
        - generate_token: Generate a token for a user.
        - get_translations: Get translation status from kleio server.
        - translate: Translate sources from kleio server.
        - translation_clean: Clean translations from kleio server.
        - get_sources: Get sources from kleio server.
        - get_report: Get report from kleio server.
        - get_url_content: Get content from Kleio Server.
        - get_home_page: Get home page from Kleio Server.
    """

    #: kleio server host
    host: str
    #: kleio server url
    url: str
    #: kleio server admin token
    kleio_admin_token: str
    #: kleio server home directory
    kleio_home: str
    #: kleio server container
    container: docker.models.containers.Container  # type: ignore

    @staticmethod
    def start(
        kleio_image: str = "timelinkserver/kleio-server",
        kleio_version: str | None = None,
        kleio_home: str | None = None,
        kleio_admin_token: str | None = None,
        kleio_server_port=8088,
        kleio_external_port=None,
        kleio_server_workers=3,
        kleio_idle_timeout=900,
        kleio_conf_dir=None,
        kleio_source_dir=None,
        kleio_stru_dir=None,
        kleio_token_db=None,
        kleio_default_stru=None,
        kleio_debug=None,
        consistency: str = "cached",
        port: int | None = None,
        update: bool = False,
        reuse: bool = True,
        stop_duplicates: bool = False,
    ):
        """Starts a kleio server in docker

        Args:
            kleio_image (str): kleio server image, defaults to "timelinkserver/kleio-server"
            kleio_version (str, optional): kleio-server image tag. ``None`` resolves to
                ``$KLEIO_VERSION`` env var, else :data:`DEFAULT_KLEIO_VERSION`
                (a pinned build, not "latest"). Pass an explicit tag (e.g.
                ``"12.9.588"`` or ``"latest"``) to override.
            kleio_home (str, optional): kleio home directory,
                                        defaults to None -> current directory
            kleio_token (str, optional): kleio server admin token,
                                    defaults to None -> generate a random token
            kleio_server_port (str, optional): kleio server port (in the container),
                                                 defaults to "8088".
            kleio_external_port (str, optional): kleio server external port (in the host),
                                                    defaults to "8089".
            kleio_server_workers (str, optional): number kleio server workers, defaults to "3".
            kleio_idle_timeout (int, optional): kleio server idle timeout, defaults to 900.
            kleio_conf_dir (str, optional): kleio server configuration directory,
                                            defaults to None.
            kleio_source_dir (str, optional): kleio server sources directory,
                                            defaults to None.
            kleio_stru_dir (str, optional): kleio server structures directory,
                                            defaults to None.
            kleio_token_db (str, optional): kleio server token database,
                                            defaults to None.
            kleio_default_stru (str, optional): kleio server default structure,
                                            defaults to None.
            kleio_debug (str, optional): kleio server debug level, defaults to None.
            consistency (str, optional): consistency of the volume mount, defaults to "cached"
            port (int, optional): port to map to 8088,
                                    defaults to None -> find a free port starting at 8088
            update (bool, optional): update kleio server image, defaults to False
            reuse (bool, optional): if True, reuse an existing kleio server container
                                    with same keio_home, defaults to True.
            stop_duplicates (bool, optional): if True, stop and remove duplicate containers
                                    with same kleio_home, defaults to False.

        Returns:
            KleioServer: KleioServer object
        """
        if kleio_image is None:
            kleio_image = "timelinkserver/kleio-server"
        if kleio_version is None:
            kleio_version = get_default_kleio_version()
        if not is_docker_running():
            raise RuntimeError("Docker is not running")
        # TODO: test if kleio_home is a valid directory

        container: docker.models.containers.Container = start_kleio_server(  # type: ignore
            image=kleio_image,
            version=kleio_version,
            kleio_home=kleio_home,
            kleio_admin_token=kleio_admin_token,
            kleio_server_port=kleio_server_port,
            kleio_external_port=kleio_external_port,
            kleio_server_workers=kleio_server_workers,
            kleio_idle_timeout=kleio_idle_timeout,
            kleio_conf_dir=kleio_conf_dir,
            kleio_source_dir=kleio_source_dir,
            kleio_stru_dir=kleio_stru_dir,
            kleio_token_db=kleio_token_db,
            kleio_default_stru=kleio_default_stru,
            kleio_debug=kleio_debug,
            consistency=consistency,
            update=update,
            reuse=reuse,
            stop_duplicates=stop_duplicates,
        )

        kserver = KleioServer(container)

        # wait for the server to be ready
        start_time = time.time()
        stop_time = 1
        timeout = 15
        while True:
            try:
                kserver.get_home_page()
                break
            except Exception as e:
                elapsed_time = time.time() - start_time
                if elapsed_time >= timeout:
                    raise RuntimeError(
                        f"Failed to start Kleio server after {timeout} seconds: {e}"
                    )
                logging.warning(
                    f"Kleio server not ready, retrying in {stop_time} seconds: {e}"
                )
                time.sleep(stop_time)
        logging.info("Kleio server started successfully")

        # The home page answers before all JSON-RPC method modules are
        # registered: translations_get has been observed to return
        # -32601 Method not found after the server started answering
        # (issue #98). The server runs multiple workers and each request
        # may be routed to a different one, so a single successful probe
        # only proves the worker that answered is ready. Require one
        # consecutive successful translations probe per worker.
        workers = kleio_server_workers if kleio_server_workers else 3
        try:
            needed = max(1, int(workers))
        except (TypeError, ValueError):
            needed = 3
        start_time = time.time()
        timeout = 60
        ready = 0
        while ready < needed:
            try:
                kserver.get_translations(path="", recurse="no")
                ready += 1
            except Exception as e:
                ready = 0
                elapsed_time = time.time() - start_time
                if elapsed_time >= timeout:
                    raise RuntimeError(
                        f"Kleio server RPC methods not ready after {timeout} seconds: {e}"
                    )
                logging.warning(
                    f"Kleio server methods not ready, retrying in {stop_time} seconds: {e}"
                )
                time.sleep(stop_time)

        return kserver

    @staticmethod
    def attach(url: str, token: str, kleio_home: str = "."):
        """Attach to a already running Kleio Server.

        Use this either to attach to a running server
        outside docker (for instance in a Prolog session)
        or to a server running in another machine (should use
        htpps url in that case)

        Args:
            url (str): kleio server url
            token (str): kleio server token
            kleio_home (str, optional): kleio server home directory

        Returns:
            KleioServer: KleioServer object

        TODO #33:
        from urllib.parse import urlparse

        url = 'http://user:token@localhost:8088/path_to_kleio_home'
        parsed_url = urlparse(url)

        print('scheme:', parsed_url.scheme)
        print('netloc:', parsed_url.netloc)
        print('path:', parsed_url.path)
        print('username:', parsed_url.username)
        print('password:', parsed_url.password)
        print('hostname:', parsed_url.hostname)
        print('port:', parsed_url.port)

        """
        return KleioServer(url=url, token=token, kleio_home=kleio_home)

    @staticmethod
    def get_server(kleio_home: str | None = None, kleio_version="latest"):
        """Check if a kleio server is running in docker mapped to a given kleio home directory.

        If yes return a KleioServer object, otherwise return None
        If a specific version is required, it can be specified in kleio_version

        Args:
            kleio_home (str, optional): kleio home directory;
                                        defaults to None -> any kleio home.

        Returns:
            KleioServer or None: KleioServer object or None
        """
        if is_docker_running() is False:
            raise Exception("Docker is not running")

        container = get_kserver_container(
            kleio_home=kleio_home, kleio_version=kleio_version
        )
        if container is not None:
            return KleioServer(container)
        else:
            return None

    @staticmethod
    def is_server_running(kleio_home: str | None = None, kleio_version="latest"):
        """Check if a kleio server is running in docker mapped to a given kleio home directory.

        Args:
            kleio_home (str, optional): kleio home directory;
                                        defaults to None -> any kleio home.
            kleio_version (str, optional): kleio server version; defaults to "latest"
                                            if not specified only checks latest
        Return True of False

        Args:
            kleio_home (str, optional): kleio home directory;
                                        defaults to None -> any kleio home.

        Returns:
            bool: True if server is running, False otherwise
        """
        if is_docker_running() is False:
            raise Exception("Docker is not running")

        container = get_kserver_container(
            kleio_home=kleio_home, kleio_version=kleio_version
        )
        return container is not None

    @staticmethod
    def find_local_kleio_home(path: str | None = None):
        """Find kleio home directory.

        Kleio home directory is the directory where Kleio Server finds sources and auxiliary
        files like structures, mappings and inferences.

        It can be in the current directory, parent directory, or tests directory.
        It can be named "kleio-home", "timelink-home", or "mhk-home".

        A special case is when the current directory is "notebooks".
        In this case, kleio-home is assumed to be the parent directory of "notebooks"
        and thus set up as the timelink-project template.

        Args:
            path (str, optional): path to start searching from;
                                defaults to None -> current directory.

        Returns:
            str: kleio home directory
        """
        return find_local_kleio_home(path=path)

    @staticmethod
    def make_token():
        """Get the kleio server token from environment or generate a new one if not set.

        Returns:
            str: kleio server token
        """
        token = os.environ.get("KLEIO_ADMIN_TOKEN")
        if token is None:
            token = random_token()
            os.environ["KLEIO_ADMIN_TOKEN"] = token
        return token

    def __init__(
        self,
        container: docker.models.containers.Container = None,  # type: ignore
        url: str | None = None,
        token: str | None = None,
        kleio_home: str | None = None,
        call_timeout: int | float = 60,
    ):
        """Not to be used directly.

        See :py:meth:`KleioServer.start` and :meth:`KleioServer.attach`

        To start a kleio server locally in docker use :meth:`KleioServer.start`

        To attach to a running kleio server, local or remote, use :meth:`KleioServer.attach`

        Args:
            container (docker.models.containers.Container): runing kleio server container;
                                        if container is None, then url, token and kleio_home
                                        must be provided.
            url (str): kleio server url if running in a different machine (container=None)
            token (str): kleio server token if running in a different machine (container=None)
            kleio_home (str): kleio server home directory. If None and container is not None
                                    then kleio_home is obtained from the container.
                                    If not none
            call_timeout (int | float): default request timeout in seconds.
        """
        if container is None:
            if url is None:
                raise ValueError("url must be provided if container is None")
            if token is None:
                raise ValueError("token must be provided if container is None")
            if kleio_home is None:
                raise ValueError("kleio_home must be provided if container is None")
            self.url = url

            self.kleio_admin_token = token
            self.kleio_home = kleio_home
            self.container = None
            self.call_timeout = call_timeout
            return

        if is_docker_running() is False:
            raise Exception("Docker is not running")

        self.container = container
        port = None
        try:
            p = list(container.attrs["HostConfig"]["PortBindings"])[0]
            port = container.attrs["HostConfig"]["PortBindings"][p][0]["HostPort"]
        except Exception as e:
            error_message = f"Could not get port from container {e}"
            logging.error(error_message)
            raise KleioServerDockerException(error_message)

        self.url = f"http://127.0.0.1:{port}"
        self.kleio_home = [
            mount["Source"]
            for mount in container.attrs["Mounts"]
            if mount["Destination"] == "/kleio-home"
        ][0]
        self.kleio_admin_token = [
            env
            for env in container.attrs["Config"]["Env"]
            if env.startswith("KLEIO_ADMIN_TOKEN")
        ][0].split("=")[1]
        self.call_timeout = call_timeout

    def set_call_timeout(self, timeout: int | float):
        """Set the default timeout used by :meth:`call`.

        Args:
            timeout (int | float): request timeout in seconds.
        """
        self.call_timeout = timeout

    def get_token(self):
        """Get the kleio server token

        Returns:
            str: kleio server token
        """
        return self.kleio_admin_token

    def get_kleio_home(self):
        """Get the kleio server home directory

        Returns:
            str: kleio server home directory
        """
        return self.kleio_home

    def get_container(self):
        """Get the kleio server container

        Returns:
            docker.models.containers.Container: kleio server container
        """
        return self.container

    def get_logs(self, **kwargs):
        """Get the logs of the kleio server container

        Args:
            **kwargs: arguments to pass to docker container logs:
            tail (str): number of lines to show from the end of the logs
            since (str): show logs since a datetime timestamp integer seconds
            until (str): show logs until a datetime timestamp integer seconds
            timestamps (bool): show timestamps
            follow (bool): follow log output

        Returns:
            str: kleio server logs

        """

        return self.container.logs(**kwargs).decode("utf-8")

    def get_url(self):
        """Get the kleio server url

        Returns:
            str: kleio server url
        """
        return self.url

    def __str__(self):
        return f"KleioServer(url={self.url}, kleio_home={self.kleio_home})"

    def call(
        self,
        method: str,
        params: dict,
        token: str | None = None,
        timeout: int | float | None = None,
    ):
        """Call kleio server API

        Args:
            method (str): kleio server API method
            params (dict): kleio server API method parameters
            token (str, optional): kleio server token; defaults to None -> use admin token
            timeout (int | float | None, optional): timeout in seconds; defaults to
                the instance `call_timeout` when None.

        Returns:
            dict: kleio server API response
        """
        url = f"{self.url}/json/"

        if token is None:
            token = self.kleio_admin_token

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        # we add the token to the params
        params["token"] = token
        rpc = request(method, params=params)
        if timeout is None:
            timeout = self.call_timeout

        response = requests.post(url, json=rpc, timeout=timeout, headers=headers)
        parsed = parse(response.json())
        if isinstance(parsed, Ok):
            return parsed.result
        elif isinstance(parsed, Error):
            code, message, data, id = parsed
            msg = f"Error {code}: {message} ({data} id:{id})"
            if code == -32006:
                raise KleioServerForbidenException("Forbiden " + msg)
            else:
                raise KleioServerException(f"Error {code}: {message} ({data} id:{id})")
        return response

    def stop(self):
        """Stop the kleio server container"""
        logging.debug(f"Stopping kleio server {self.container.name}")
        self.container.reload()
        if self.container.status != "running":
            self.container.reload()
            if self.container.status != "running":
                sleep(5)
            self.container.reload()
            if self.container.status != "running":
                raise KleioServerDockerException("Container is not running")
        self.container.stop()
        try:
            self.container.remove()
        except Exception as e:
            print(f"Error removing container: {e} {self.container.name}")
            pass
        return

    def invalidate_user(self, user: str):
        """Invalidate a user

        Args:
            user (str): user to invalidate

        Returns:
            dict: kleio server API response
        """
        pars = {"user": user}
        return self.call("users_invalidate", pars)

    def generate_token(self, user: str, info: TokenInfo):
        """Generate a token for a user

        Args:
            user (str): user to generate token for
            info (TokenInfo): token information

        Returns:
            dict: kleio server API response
        """
        pars = {"user": user, "info": info.model_dump()}
        return str(self.call("tokens_generate", pars))

    def get_translations(
        self,
        path: str,
        recurse: str | bool = True,
        status: str | None = None,
        token: str | None = None,
    ) -> list[KleioFile]:
        """Get translation status from kleio server.

        Returns the translation status of the kleio files in path.

        Args:
            path (str): Path to the directory in sources.
            recurse (str): If "yes", or True, recurse in subdirectories.
            status (str, optional): Filter by translation status. Options include:

                V = valid translations
                T = need translation (source more recent than translation)
                E = translation with errors
                W = translation with warnings
                P = translation being processed
                Q = file queued for translation

            token (str, optional): Kleio server token.

        Returns:
            list[KleioFile]: List of KleioFile objects.

        """
        if recurse is True:
            recurse = "yes"
        elif recurse is False:
            recurse = "no"

        if path is None:
            path = ""

        path = str(path)

        if status is None:
            pars = {"path": path, "recurse": recurse}
        else:
            pars = {"path": path, "recurse": recurse, "status": status}
        # The server briefly stops knowing translations_get while it reloads
        # its method modules (e.g. while processing translate requests):
        # -32601 Method not found. Transient, so retry a few times (issue #98).
        max_attempts = 6
        for attempt in range(max_attempts):
            try:
                translations = self.call("translations_get", pars, token=token)
                break
            except KleioServerException as e:
                if "-32601" not in str(e) or attempt == max_attempts - 1:
                    raise
                logging.warning(
                    "translations_get not available, retrying in 2s"
                    f" (attempt {attempt + 1}/{max_attempts}): {e}"
                )
                time.sleep(2)
        result = []
        for t in translations:
            # Use model_validate if KleioFile is a Pydantic model to avoid missing argument errors
            kfile = KleioFile.model_validate(t)
            result.append(kfile)
        return result

    def translate(
        self,
        path: str,
        recurse: str = "yes",
        spawn: str = "yes",
        token=None,
        structure: str | None = None,
    ):
        """Translate sources from kleio server

        :param path: path to the directory in sources
        :type path: str
        :param recurse: if "yes" recurse in subdirectories
        :type recurse: str, optional
        :param spawn: if "yes" spawn a translation process for each file
        :type spawn: str, optional
        :param structure: optional structure identifier for the translation.
            If omitted, the server uses its default structure.
        :type structure: str, optional

        :return: kleio server API response
        :rtype: dict
        """
        pars = {"path": path}
        if recurse is True:
            recurse = "yes"
        elif recurse is False:
            recurse = "no"

        if recurse is not None:
            pars["recurse"] = recurse
        if spawn is not None:
            pars["spawn"] = spawn
        if structure is not None:
            pars["structure"] = structure

        return self.call("translations_translate", pars), token

    def translation_clean(self, path: str, recurse: str):
        """clean translations from kleio server

        Removes translation results from kleio server.

        :param path: path to the directory in sources
        :type path: str
        :param recurse: if "yes" recurse in subdirectories
        :type recurse: str

        :return: kleio server API response
        :rtype: dict
        """
        pars = {"path": path, "recurse": recurse}
        return self.call("translations_delete", pars)

    def get_sources(self, path: str, recurse: str | bool = True, token=None):
        """Get list of sources from kleio server

        :param path: path to the directory in sources
        :type path: str
        :param recurse: if "yes" or True, recurse in subdirectories
        :type recurse: str

        :return: kleio server API response
        :rtype: dict
        """
        if recurse is True:
            recurse = "yes"
        elif recurse is False:
            recurse = "no"

        pars = {"path": path, "recurse": recurse}
        return self.call("sources_get", pars, token=token)

    def get_report(self, rpt_url: str | KleioFile | None, token=None) -> str | None:
        """Get report from kleio server

        Args:

            rpt_url (str | KleioFile): report file url or KleioFile object
            token (str, optional): Kleio server token; defaults to None -> use admin token.

            Returns:
                str: report content
        """
        if isinstance(rpt_url, KleioFile):
            rpt_url = rpt_url.rpt_url

        if rpt_url is None:
            return None

        if not rpt_url.startswith("/"):
            rpt_url = f"/{rpt_url}"

        server_url = f"{self.get_url()}{rpt_url}"
        return self.get_url_content(server_url, token=token)

    def get_source(self, src: str | KleioFile, token=None) -> str:
        """Get the texto of a source

        Args:
            src (str | KleioFile): source file url or KleioFile object
            token (str, optional): Kleio server token; defaults to None -> use admin token.

        Returns:
            str: source text
        """
        if isinstance(src, KleioFile):
            url = src.source_url

        if not url.startswith("/"):
            url = f"/{url}"

        server_url = f"{self.get_url()}{url}"
        return self.get_url_content(server_url, token=token)

    def get_url_content(self, server_url: str, token=None, timeout=30) -> str:
        """Get content from Kleio Server

        Args:
            server_url (str): url of the content in the Kleio Server
            token (str, optional): Kleio server token; defaults to None -> use admin token.
            timeout (int, optional): timeout in seconds; defaults to 30.

        """
        if token is None:
            token = self.get_token()
        headers = {"Authorization": f"Bearer {token}"}
        req = urllib.request.Request(server_url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as source:
            response_content = source.read().decode("utf-8")
            return response_content

    def get_home_page(self, token=None) -> str:
        """Get home page from Kleio Server

        Args:
            server_url (str): url of the content in the Kleio Server

        """
        if token is None:
            token = self.get_token()
        if token is None:
            headers = {}
        else:
            headers = {"Authorization": f"Bearer {token}"}
        req = urllib.request.Request(self.get_url(), headers=headers)
        with urllib.request.urlopen(req) as source:
            response_content = source.read().decode("utf-8")
            return response_content

    def extract_version_info(
        self, home_page_content: str
    ) -> Optional[Tuple[str, str, str]]:
        """Extract version information from the home page content.

        Args:
            home_page_content (str): The content of the home page.

        Returns:
            Optional[Tuple[str, str, str]]: A tuple containing the version number, build number, and date of build,
                                            or None if the information could not be extracted.
        """
        pattern = (
            r"Version: KleioTranslator - server version (\d+\.\d+) - build "
            r"(\d+) (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})"
        )
        match = re.search(pattern, home_page_content)
        if match:
            version = match.group(1)
            build_number = match.group(2)
            build_date = match.group(3)
            return version, build_number, build_date
        # if not just return the line starting with "KleioTranslator - server version"
        else:
            pattern = r"KleioTranslator - server version.*"
            match = re.search(pattern, home_page_content)
            if match:
                line = match.group(0)
                return line, "dev", "nobuild"
        return None

    def get_version_info(self) -> Optional[Tuple[str, str, str]]:
        """Fetch the home page and extract version information.

        Returns:
            Optional[Tuple[str, str, str]]: A tuple containing the version number, build number, and date of build,
                                            or None if the information could not be extracted.
        """
        home_page_content = self.get_home_page()
        return self.extract_version_info(home_page_content)

    def __repr__(self):
        return f"KleioServer(url={self.get_url()}, kleio_home={self.get_kleio_home()})"


def is_docker_running():
    """Check if docker is running"""
    try:
        client = docker.from_env()
        client.ping()
        return True
    except Exception as exec:
        logging.error(f"Could not connect to Docker. Is it running? {exec}")
        return False


def find_local_kleio_home(path: str | None = None):
    """Find kleio home directory.

    Kleio home directory is the directory where Kleio Server finds sources and auxiliary
        files like structures, mappings and inferences.

    There are two types of Kleio home directories:
        * A project directory, which contains a "sources" subdirectory and optionally
              "structures","inferences" and also optionally a ".timelink-project"
        * a multiple project directory, which contains multiple project directories
          and optionally a ".timelink-home" file.

    It can be in the current directory, parent directory, or tests directory.
    It can be named "kleio-home", "timelink-home", or "mhk-home".

    Special cases:
       * if the current directory is a project directory its considered kleio_home
       * if the current directory is "notebooks", kleio-home is assumed that Kleio home
            to be the parent directory of "notebooks"
       * if there is a "tests" subdirectory, kleio-home is searched in childs of "tests"
    """
    kleio_home = None
    timelink_home_names = ["kleio-home", "timelink-home", "mhk-home"]

    if path is None:
        # get the current directory
        current_dir = os.getcwd()
    else:
        current_dir = path

    # Part I check if the current directory is a project or multiple project directory
    # test if there is a file named ".timelink-project"
    if os.path.isfile(f"{current_dir}/.timelink-project"):
        if os.path.isdir(f"{current_dir}/sources"):
            return current_dir
        else:
            raise ValueError(
                f"Directory {current_dir} has a '.timelink-project' file but it is not a valid kleio project directory,"
                " must have a sources subdirectory"
            )

    # test if there is a file named ".timelink-home"
    # if yes the directory must have a "projects" subdirectory or a "sources" subdirectory
    # and also have a "system" subdirectory
    if os.path.isfile(f"{current_dir}/.timelink-home"):
        if os.path.isdir(f"{current_dir}/projects") or (
            os.path.isdir(f"{current_dir}/sources")
            and os.path.isdir(f"{current_dir}/system")  # noqa: W503
        ):
            return current_dir
        else:
            raise ValueError(
                f"Directory {current_dir} has a '.timelink-home' file but it is not a valid kleio home directory,"
                " must have a 'projects' subdirectory or both 'sources' and 'system' subdirectories"
            )

    # no placeholder files try to guess which type it is
    # test if there is a "sources" subdirectory and not a "system" subdirectory it is a project directory
    if not os.path.isdir(f"{current_dir}/system") and os.path.isdir(
        f"{current_dir}/sources"
    ):  # noqa: W503
        return current_dir
    # if there is a "sources" and a "system" subdirectory it is a kleio home directory
    if os.path.isdir(f"{current_dir}/system") and os.path.isdir(
        f"{current_dir}/sources"
    ):  # noqa: W503
        return current_dir

    # if there is a "projects" subdirectory it is a kleio home directory
    if os.path.isdir(f"{current_dir}/projects"):
        return current_dir

    # Part II current directory is not a project or multiple project directory
    # search for kleio-home in current directory, parents of current directory
    # get the user home directory
    user_home = os.path.expanduser("~")

    # check if current_dir is "notebooks"
    if os.path.basename(current_dir) == "notebooks":
        kleio_home = os.path.dirname(current_dir)
    # check if current dir is one of the timelink home names
    elif os.path.basename(current_dir) in timelink_home_names:
        kleio_home = os.path.dirname(current_dir)
    else:
        # check if kleio-home exists in current directory,
        # parents of current directory up to user_home,
        # or tests sub directory of current directory
        dir_path = current_dir
        while dir_path != user_home:
            for home_dir in timelink_home_names:
                if os.path.isdir(f"{dir_path}/{home_dir}"):
                    kleio_home = f"{dir_path}/{home_dir}"
                    break
            if kleio_home:
                break
            dir_path = os.path.dirname(dir_path)
            if dir_path == os.path.dirname(dir_path):
                break  # we reached the root
        if kleio_home is None:
            # check if current_dir is "tests"
            if os.path.isdir(f"{current_dir}/tests"):
                dir_path = f"{current_dir}/tests"
                # check if kleio-home exists in tests directory
                for home_dir in timelink_home_names:
                    if os.path.isdir(f"{dir_path}/{home_dir}"):
                        kleio_home = f"{dir_path}/{home_dir}"
                        break
    if kleio_home is None:
        kleio_home = current_dir
    return kleio_home


def is_project_directory(path: str, add_placeholder: bool = True) -> bool:
    """Check if a directory is a kleio project directory

    A kleio project directory must have a "sources" subdirectory
    and optionally a ".timelink-project" file.

    Args:
        path (str): path to the directory to check
        add_placeholder (bool, optional): if True, add a placeholder file
                                        ".timelink-project" if the directory is a project directory

    Returns:
        bool: True if the directory is a kleio project directory, False otherwise
    """
    is_project_dir = False
    if os.path.isfile(f"{path}/.timelink-project"):
        if os.path.isdir(f"{path}/sources"):
            is_project_dir = True
        else:
            raise ValueError(
                f"Directory {path} has a '.timelink-project' file but it is not a valid kleio project directory,"
                " must have a sources subdirectory"
            )
    if not os.path.isdir(f"{path}/system") and os.path.isdir(
        f"{path}/sources"
    ):  # noqa: W503
        is_project_dir = True
    else:
        is_project_dir = False

    if is_project_dir and add_placeholder:
        # add a placeholder file if it does not exist
        if not os.path.isfile(f"{path}/.timelink-project"):
            with open(f"{path}/.timelink-project", "w") as f:
                f.write("# This is a kleio project directory\n")
    return is_project_dir


def is_timelink_home_directory(path: str, add_placeholder: bool = True) -> bool:
    """Check if a directory is a kleio home directory

    A kleio home directory must have a "projects" subdirectory
    or both "sources" and "system" subdirectories,
    and optionally a ".timelink-home" file.

    Args:
        path (str): path to the directory to check
        add_placeholder (bool, optional): if True, add a placeholder file
                                        if it does not exist; defaults to True.

    Returns:
        bool: True if the directory is a kleio home directory, False otherwise
    """
    is_home_dir = False
    if os.path.isfile(f"{path}/.timelink-home"):
        if os.path.isdir(f"{path}/projects") or (
            os.path.isdir(f"{path}/sources")
            and os.path.isdir(f"{path}/system")  # noqa: W503
        ):
            is_home_dir = True
        else:
            raise ValueError(
                f"Directory {path} has a '.timelink-home' file but it is not a valid kleio home directory,"
                " must have a 'projects' subdirectory or both 'sources' and 'system' subdirectories"
            )
    if os.path.isdir(f"{path}/projects"):
        is_home_dir = True
    elif os.path.isdir(f"{path}/system") and os.path.isdir(
        f"{path}/sources"
    ):  # noqa: W503
        is_home_dir = True
    else:
        is_home_dir = False

    if is_home_dir and add_placeholder:
        # add a placeholder file if it does not exist
        if not os.path.isfile(f"{path}/.timelink-home"):
            with open(f"{path}/.timelink-home", "w") as f:
                f.write("# This is a kleio home directory\n")
    return is_home_dir


def get_kserver_home(
    container: docker.models.containers.Container = None,  # type: ignore
    container_number: int = 0,
    kleio_version="latest",
):
    """Get the kleio server home directory
       Requires a container running kleio server or a container number
       If container number is given, the container is obtained
       from the list of running kleio server containers.

    Args:
        container (docker.models.containers.Container, optional): kleio server container;
                                                         defaults to None -> get by number.
        container_number (int, optional): container number. Defaults to 0.
        kleio_version (str, optional): kleio server version; defaults to "latest"

    Returns the volume mapped to /kleio-home in the kleio server container"""

    if container is None:
        container_list = get_kserver_container_list(kleio_version=kleio_version)
        if container_list is not None:
            container = container_list[container_number]

    kleio_home = None
    if container is not None:
        kleio_home_mount = [
            mount["Source"]
            for mount in container.attrs["Mounts"]
            if mount["Destination"] == "/kleio-home"
        ]
        if len(kleio_home_mount) > 0:
            kleio_home = kleio_home_mount[0]
        else:
            kleio_home = None
    return kleio_home


def list_kleio_server_containers(
    kleio_version: str | None = None,
) -> list[tuple[str, str, int, docker.models.containers.Container]]:  # type: ignore
    """List running kleio server containers

    Args:
        kleio_version (str, optional): kleio server version; defaults
                                    to None -> any version.
    Returns:
        a tuple (name, kleio_home, port, token, container) for each container
    """
    containers: list[docker.models.containers.Container] = get_kserver_container_list(  # type: ignore
        kleio_version=kleio_version
    )

    if containers is None or len(containers) == 0:
        return []

    result = []
    for container in containers:
        kleio_home = get_kserver_home(container)
        p = list(container.attrs["HostConfig"]["PortBindings"])[0]
        port = container.attrs["HostConfig"]["PortBindings"][p][0]["HostPort"]
        token = get_kserver_token(container)
        result.append((container.name, kleio_home, port, token, container))
    return result


def get_kserver_container(
    kleio_home: str | None = None,
    kleio_version: str | None = "latest",
    stop_duplicates=False,
):
    """Check if a kleio server is running in docker, possibly mapped to
    a given kleio home directory.

    Args:
        kleio_home (str, optional): kleio home directory; defaults to None -> any kleio home.
        kleio_version (str, optional): kleio server version; defaults to "latest"
                                        if not specified only checks latest
        stop_duplicates (bool, optional): if True, stop and remove duplicate containers
                                        with same kleio_home; defaults to False.
    Returns:
        docker.models.containers.Container: the Kleio server container
    """

    containers: list[docker.models.containers.Container] = get_kserver_container_list(  # type: ignore
        kleio_version=kleio_version
    )

    if containers is None:
        return None
    elif kleio_home is not None:
        found = False
        kleio_home = os.path.abspath(kleio_home)
        for container in containers:
            kleio_home_mount = [
                mount["Source"]
                for mount in container.attrs["Mounts"]
                if mount["Destination"] == "/kleio-home"
            ]
            if kleio_home_mount[0] == kleio_home:
                if not found:
                    first_found = container
                    found = True
                else:
                    if stop_duplicates:
                        container.stop()
                        container.remove()
                    else:
                        break

        if not found:
            return None
        else:
            return first_found
    else:
        return containers[0]


def get_kserver_container_list(
    kleio_version: str | None = None,
) -> None | List[docker.models.containers.Container]:  # type: ignore
    """Get the Kleio server containers currently running in docker

    Running containers are inspected to detect
    those based on images with "kleio-server" on a tag.

    Args:
        kleio_version (str, optional): kleio server version; defaults to "latest"
    Returns:
        docker.models.containers.Container: the Kleio server container
    """
    if is_docker_running() is False:
        raise Exception("Docker is not running")

    client: docker.DockerClient = docker.from_env()

    allcontainers = client.containers.list(all=False)
    allimages_tags = [(t, c) for c in allcontainers for t in c.image.tags]

    if kleio_version is None:
        containers = {c for t, c in allimages_tags if "kleio-server" in t}
    else:
        containers = {
            c for t, c in allimages_tags if f"kleio-server:{kleio_version}" in t
        }

    if len(containers) > 0:
        return list(containers)
    else:
        return None


def get_kserver_token(
    container: docker.models.containers.Container = None,  # type: ignore
    container_number: int = 0,
    kleio_version="latest",
) -> str:
    """Get the Kleio server container admin token

    Args:
        container (docker.models.containers.Container, optional): kleio server container;
                                            defaults to None -> get the first container.
        container_number (int, optional): container number. Defaults to 0.
        kleio_version (str, optional): kleio server version; defaults to "latest"

    Returns:
        str: the kleio server container token
    """
    if container is None:
        container_list = get_kserver_container_list(kleio_version=kleio_version)
        if container_list is not None and len(container_list) > container_number:
            container = container_list[container_number]
        else:
            raise ValueError("No running Kleio server containers found")

    token = [
        env
        for env in container.attrs["Config"]["Env"]
        if env.startswith("KLEIO_ADMIN_TOKEN")
    ][0].split("=")[1]
    return token


def find_free_port(from_port: int = 8088, to_port: int = 8099):
    """A port of the range that Docker can publish a Kleio server on

    Args:
        from_port (int, optional): first port of the range. Defaults to 8088.
        to_port (int, optional): last port of the range. Defaults to 8099.

    Returns:
        int: the first port of the range that is free.

    Raises:
        OSError: no port of the range is free.
    """
    for port in range(from_port, to_port + 1):
        if _port_is_free(port):
            return port
    raise OSError("No free ports available in the range 8088-8099")


def _port_is_free(port: int) -> bool:
    """Whether Docker can publish a server on ``port``: nothing listens on it

    A server that stopped leaves its port in TIME_WAIT for a minute (on
    Linux, where the proxy of Docker closes the connections of the host):
    a plain bind fails there, while Docker, which binds with SO_REUSEADDR,
    takes the port all the same. Twelve servers started in a minute exhausted
    the range that way. So when the plain bind fails, the port is still free
    if a bind with SO_REUSEADDR succeeds and nothing accepts a connection
    on it. On Linux that bind goes over a connection in TIME_WAIT only when
    the socket that left it had the flag too, as the proxy of Docker has.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("localhost", port))
            return True
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("localhost", port))
        except OSError:
            return False
    # a server bound on all the addresses (as Docker publishes) does not stop
    # that bind on Linux: ask it
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(("127.0.0.1", port))
        except OSError as exc:
            return exc.errno == errno.ECONNREFUSED
        return False


def start_kleio_server(
    image: str = "timelinkserver/kleio-server",
    version: str | None = None,
    kleio_home: str | None = None,
    kleio_admin_token: str | None = None,
    kleio_server_port=8088,
    kleio_external_port=None,
    kleio_server_workers=3,
    kleio_idle_timeout=900,
    kleio_conf_dir=None,
    kleio_source_dir=None,
    kleio_stru_dir=None,
    kleio_token_db=None,
    kleio_default_stru=None,
    kleio_debug=None,
    consistency: str = "cached",
    update: bool = False,
    reuse: bool = True,
    stop_duplicates: bool = False,
):
    """Starts a kleio server in docker

    Args:
        image (str, optional): kleio server image. Defaults to "time-link/kleio-server".
        version (str | None, optional): kleio-server version; defaults to "latest".
        kleio_home (str | None, optional): kleio home directory. Defaults to current directory.
        kleio_admin_token (str | None, optional): kleio server token; if None -> generate a random token.
        kleio_server_port (str, optional): kleio server port (in the container). Defaults to "8088".
        kleio_external_port (str, optional): kleio server external port (in the host).
        kleio_server_workers (str, optional): number kleio server workers. Defaults to "3".
        kleio_idle_timeout (int, optional): kleio server idle timeout. Defaults to 900.
        kleio_conf_dir (str, optional): kleio server configuration directory. Defaults to None.
        kleio_source_dir (str, optional): kleio server sources directory. Defaults to None.
        kleio_stru_dir (str, optional): kleio server structures directory. Defaults to None.
        kleio_token_db (str, optional): kleio server token database. Defaults to None.
        kleio_default_stru (str, optional): kleio server default structure. Defaults to None.
        kleio_debug (str, optional): kleio server debug level. Defaults to None.

        consistency (str, optional): consistency of the volume mount. Defaults to "cached".
        port (int, optional): port to map to 8088, if none find a free port starting at 8088.
        update (bool, optional): update kleio server image. Defaults to False.
        reuse (bool, optional): if True, reuse an existing kleio server container
                                    with same keio_home; defaults to True.
        stop_duplicates (bool, optional): if True, stop and remove duplicate containers

    Usage:
        update=True will pull the latest image; if it is newer than existing one
        any container running with the same kleio_home will be stopped and removed,
        a new container will be started with the new image and reuse=True will be ignored.

    """
    # check if kleio server is already running in docker
    if is_docker_running() is False:
        raise RuntimeError("Docker is not running")

    exists = get_kserver_container(
        kleio_home=kleio_home, kleio_version=version, stop_duplicates=stop_duplicates
    )

    client = docker.from_env()
    if update is True:
        if version is None:
            get_version = "latest"
        else:
            get_version = version

        # Pull the latest image
        logging.info(
            "Pulling the latest image: timelinkserver/kleio-server:%s", get_version
        )
        latest_image = client.images.pull(
            "timelinkserver/kleio-server", tag=get_version
        )

        # Get the currently used image
        current_image = client.images.get(f"timelinkserver/kleio-server:{get_version}")

        # Compare the IDs
        if latest_image.id != current_image.id:
            logging.info("A newer version is available.")
            if exists is not None:
                logging.info("Current container was stopped and removed.")
                exists.stop()
                exists.remove()
                exists = None

        else:
            logging.info("You are using Kleio Server %s (updated)", get_version)

    if exists is not None:
        if reuse:
            logging.warning(f"Reusing existing container {exists.name}")
            return exists

    # if kleio_home is None, use current directory
    if kleio_home is None:
        kleio_home = os.getcwd()
    else:
        kleio_home = os.path.abspath(kleio_home)
        # check if dir exists
        if not os.path.exists(kleio_home):
            raise FileNotFoundError(f"Directory {kleio_home} does not exist")

    # ensure that kleio_home/system/conf/kleio exists
    # TODO: remove this
    # os.makedirs(f"{kleio_home}/system/conf/kleio", exist_ok=True)

    if kleio_admin_token is None:
        kleio_admin_token = random_token()

    if kleio_external_port is None:
        kleio_external_port = find_free_port(8088, 8099)

    kleio_env = dict()
    if kleio_conf_dir is not None:
        kleio_env["KLEIO_CONF_DIR"] = kleio_conf_dir
    if kleio_source_dir is not None:
        kleio_env["KLEIO_SOURCE_DIR"] = kleio_source_dir
    if kleio_stru_dir is not None:
        kleio_env["KLEIO_STRU_DIR"] = kleio_stru_dir
    if kleio_token_db is not None:
        kleio_env["KLEIO_TOKEN_DB"] = kleio_token_db
    if kleio_default_stru is not None:
        kleio_env["KLEIO_DEFAULT_STRU"] = kleio_default_stru
    if kleio_debug is not None:
        kleio_env["KLEIO_DEBUG"] = kleio_debug
    if kleio_server_workers is not None:
        kleio_env["KLEIO_SERVER_WORKERS"] = kleio_server_workers
    if kleio_idle_timeout is not None:
        kleio_env["KLEIO_IDLE_TIMEOUT"] = kleio_idle_timeout
    if kleio_admin_token is not None:
        kleio_env["KLEIO_ADMIN_TOKEN"] = kleio_admin_token
    if kleio_home is not None:
        kleio_env["KLEIO_HOME"] = kleio_home
    if kleio_server_port is not None:
        kleio_env["KLEIO_SERVER_PORT"] = kleio_server_port

    kleio_container = client.containers.run(
        image=f"{image}:{version}",
        detach=True,
        ports={f"{kleio_server_port}/tcp": kleio_external_port},
        environment=kleio_env,
        mounts=[
            docker.types.Mount(  # type: ignore
                target="/kleio-home",
                source=kleio_home,
                type="bind",
                read_only=False,
                consistency=consistency,
            )
        ],
    )

    timeout = 15
    stop_time = 1
    elapsed_time = 0
    # this necessary to get the status
    cont = client.containers.get(kleio_container.id)  # type: ignore
    while cont.status not in ["running"] and elapsed_time < timeout:
        sleep(stop_time)
        cont = client.containers.get(kleio_container.id)  # type: ignore
        elapsed_time += stop_time
    if cont.status != "running":
        raise RuntimeError("Kleio server did not start")

    return kleio_container


def random_token(length=32):
    """Generate a random token"""
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(secrets.choice(alphabet) for i in range(length))


def stop_kleio_server(container: docker.models.containers.Container = None):  # type: ignore
    """Stop kleio server"""
    if is_docker_running() is False:
        raise Exception("Docker is not running")

    if container is None:
        container = get_kserver_container()

    container = get_kserver_container()
    container.stop()
    container.remove()
