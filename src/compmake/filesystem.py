import os
import pickle
import random
import sqlite3
import stat
import time
import traceback
from abc import ABC
from abc import abstractmethod
from asyncio import CancelledError
from collections.abc import Callable
from collections.abc import Iterator
from typing import Any
from typing import NewType

import dill
from zuper_commons.fs import DirPath
from zuper_commons.fs import FilePath
from zuper_commons.fs import joinf
from zuper_commons.fs import realpath
from zuper_commons.fs import write_ustring_to_utf8_file
from zuper_commons.types import TM
from zuper_commons.types import contextmanager
from zuper_utils_timing import new_timeinfo

from . import logger
from .exceptions import SerializationError

__all__ = [
    "StorageFilesystem",
    "StorageFilesystemSessionInterface",
    "StorageKey",
]


def track_time[X](x: X) -> X:
    return x


trace_queries = False

StorageKey = NewType("StorageKey", str)

DEBUG_STORAGE = False

# SQLite concurrency and durability settings for multi-process compmake storage (MCDP-1674).
SQLITE_TIMEOUT_SECONDS = 60.0
SQLITE_BUSY_TIMEOUT_MS = 60_000
SQLITE_WAL_AUTOCHECKPOINT_PAGES = 1000
SQLITE_RETRY_ATTEMPTS = 8
SQLITE_RETRY_BASE_SLEEP_SECONDS = 0.02
SQLITE_RETRY_MAX_SLEEP_SECONDS = 1.0


def _is_sqlite_locked_error(exc: sqlite3.OperationalError) -> bool:
    """Return True when an OperationalError reflects a transient SQLite lock or busy condition."""
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _run_with_sqlite_retry[X](op: Callable[[], X]) -> X:
    """Execute a single idempotent SQLite operation, retrying with jittered backoff on lock/busy errors."""
    for attempt in range(SQLITE_RETRY_ATTEMPTS):
        try:
            return op()
        except sqlite3.OperationalError as exc:
            # Propagate non-lock errors immediately and stop once retry budget is exhausted.
            if not _is_sqlite_locked_error(exc) or attempt + 1 >= SQLITE_RETRY_ATTEMPTS:
                raise
            delay = min(SQLITE_RETRY_MAX_SLEEP_SECONDS, SQLITE_RETRY_BASE_SLEEP_SECONDS * (2**attempt))
            time.sleep(delay * (0.5 + random.random()))
    raise RuntimeError("unreachable")


class StorageFilesystem:
    basepath: DirPath
    method: str
    """ `pickle` or `dill` """
    file_extension: str

    def __init__(self, basepath: DirPath, compress: bool = True):
        if not compress:
            raise Exception()
        self.ncursor = 0
        self.nsessions = 0
        self.basepath = realpath(basepath)
        if not os.path.exists(self.basepath):
            os.makedirs(self.basepath, exist_ok=True)
        self.fn = os.path.join(self.basepath, "db.sqlite")
        existed = os.path.exists(self.fn)
        if not existed:
            logger.info(f"The database {self.fn!r} did not exist: creating.")
        # Use autocommit (isolation_level=None) so single statements never open implicit DEFERRED
        # transactions that fail immediately on read-to-write lock upgrade without waiting for busy_timeout.
        self.con = sqlite3.connect(self.fn, timeout=SQLITE_TIMEOUT_SECONDS, isolation_level=None)
        self._configure_sqlite()

        self.method = "pickle"
        # self.method = method= "dill"
        # check_format = False  # XXX: quadratic complexity!
        # others = []
        # if compress:
        #     self.file_extension = f".{method}.gz"
        #     if check_format:
        #         others = list(self.keys0(f".{method}"))
        # else:
        #     self.file_extension = f".{method}"
        #     if check_format:
        #         others = list(self.keys0(f".{method}.gz"))
        # if others:
        #     msg = f"Extension is {self.file_extension} but found {len(others)} files with other extension."
        #     msg += f" Check that you did not use compress = {not compress} somewhere else."
        #     raise ZException(msg, others=others)

        # create a bunch of files that contain shortcuts
        create_scripts(self.basepath)

    def _configure_sqlite(self) -> None:
        """Configure WAL mode, NORMAL sync, busy_timeout, and ensure the schema exists without races."""
        # Set busy_timeout first so concurrent PRAGMA and DDL statements wait rather than failing immediately.
        self.con.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")

        # Enable WAL so readers and writers do not block each other; NORMAL sync avoids per-write fsyncs.
        def _set_pragmas() -> None:
            self.con.execute("PRAGMA journal_mode = WAL")
            self.con.execute("PRAGMA synchronous = NORMAL")
            self.con.execute(f"PRAGMA wal_autocheckpoint = {SQLITE_WAL_AUTOCHECKPOINT_PAGES}")

        _run_with_sqlite_retry(_set_pragmas)

        # Use IF NOT EXISTS so concurrent first-time opens never race on table creation.
        def _create_table() -> None:
            with self.cursor("create") as cur:
                cur.execute(
                    """
                    create table if not exists fs_blobs(blob_key text not null primary key , blob_value blob)
                    """
                )

        _run_with_sqlite_retry(_create_table)

    @contextmanager
    def session(self) -> "Iterator[StorageFilesystemSession]":
        self.nsessions += 1
        with self.cursor() as cur:
            yield StorageFilesystemSession(self, cur)

    @contextmanager
    def cursor(self, desc: str | None = "no-desc", /) -> Iterator[sqlite3.Cursor]:
        self.ncursor += 1
        # if self.ncursor > 1000:
        #     raise Exception(f"Too many cursors {self.ncursor}")
        t0 = time.perf_counter()
        cur = self.con.cursor()
        t1 = time.perf_counter()
        try:
            yield cur
        finally:
            cur.close()
            t2 = time.perf_counter()
            total = t2 - t0
            if total > 0.05:  # or self.ncursor % 10000 == 0:
                if DEBUG_STORAGE:
                    logger.debug(
                        f"\nsqlite3: cursors={self.ncursor} sessions={self.nsessions} total {total * 1000:.3f}ms open {(t1 - t0) * 1000:.3f}ms, close "
                        f"{(t2 - t1) * 1000:.3f}ms for {desc}\n"
                    )

    def close(self) -> None:
        if DEBUG_STORAGE:
            logger.debug(f"\nsqlite3: cursors={self.ncursor} sessions={self.nsessions}, now closing\n")
        self.con.close()

    def __repr__(self) -> str:
        return f"FilesystemDB({self.basepath!r};{self.file_extension})"

    def fetchone(self, sql: str, args: TM[Any], *, desc: str | None = "") -> TM[object] | None:
        def _op() -> TM[object] | None:
            with self.cursor(f"{desc}/fetchone") as cur:
                cur.execute(sql, args)
                return cur.fetchone()

        return _run_with_sqlite_retry(_op)

    @track_time
    def sizeof(self, key: StorageKey) -> int:
        sql = """
            select length(blob_value) from fs_blobs where blob_key = ?
        """
        row = self.fetchone(
            sql,
            (key,),
            desc=f"{key}/sizeof",
        )
        if row is None:
            raise KeyError(key)
        (res,) = row
        assert isinstance(res, int)
        return res
        # statinfo = os.stat(filename)
        # return statinfo.st_size

    @track_time
    def __getitem__(self, key: StorageKey) -> object:
        if trace_queries:
            logger.debug("R %s" % str(key))

        # self.check_existence()
        sql = """
              select blob_value from fs_blobs where blob_key = ?
       """

        blob_value_ = self.fetchone(sql, (key,), desc=f"{key}/get")
        if blob_value_ is None:
            raise KeyError(key)
        (data,) = blob_value_

        if self.method == "pickle":
            return pickle.loads(data)
        elif self.method == "dill":
            return dill.loads(data)
        else:
            raise NotImplementedError(self.method)

    # def check_existence(self) -> None:
    #     if not self.checked_existence:
    #         self.checked_existence = True
    #         if not os.path.exists(self.basepath):
    #             # logger.info('Creating filesystem db %r' % self.basepath)
    #             os.makedirs(self.basepath, exist_ok=True)

    @track_time
    def __setitem__(self, key: StorageKey, value: object) -> None:  # @ReservedAssignment
        if trace_queries:
            logger.debug(f"W {str(key)}")
        # DOSYNC = False
        ti = new_timeinfo()
        try:
            # self.check_existence()

            # filename = self.filename_for_key(key)

            if self.method == "pickle":
                try:
                    with ti.timeit("safe_pickle_dump"):
                        data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
                    #     safe_pickle_dump(value, filename)
                    # if DOSYNC:
                    #     with ti.timeit("os.sync"):
                    #         os.sync()  # flush everything

                    # assert os.path.exists(filename)
                except KeyboardInterrupt:
                    raise
                except CancelledError:
                    raise
                except BaseException as e:
                    msg = f"Cannot set key {key!r}: cannot pickle object of class {value.__class__.__name__}"
                    # raise SerializationError(msg, tb=traceback.format_exc(), ob=value) from e
                    # logger.error(msg, e=traceback.format_exc())
                    # logger.exception(e)
                    # emsg = find_pickling_error(value)
                    # logger.error(emsg)
                    raise SerializationError(msg, tb=traceback.format_exc(), value=value) from e
            elif self.method == "dill":
                dill.settings["recurse"] = True
                dill.settings["byref"] = True
                data = dill.dumps(value)
                # with safe_write(filename, "wb") as f:
                #     return dill.dump(value, f)
            else:
                raise NotImplementedError(self.method)
        finally:
            pass
            # print(ti.pretty())

        sql = """
        insert into fs_blobs(blob_key, blob_value) values (?, ?)
        on conflict(blob_key) do update set blob_value = excluded.blob_value
        """

        def _op() -> None:
            with self.cursor(f"{key}/insert") as cur:
                cur.execute(sql, (key, data))

        _run_with_sqlite_retry(_op)

    @track_time
    def __delitem__(self, key: StorageKey) -> None:
        sql = """
        delete from fs_blobs where blob_key = ?
        """

        def _op() -> None:
            with self.cursor(f"{key}/delete") as cur:
                cur.execute(sql, (key,))

        _run_with_sqlite_retry(_op)

        # filename = self.filename_for_key(key)
        # if not os.path.exists(filename):
        #     msg = "I expected path %s to exist before deleting" % filename
        #     raise ValueError(msg)
        # os.remove(filename)

    @track_time
    def __contains__(self, key: StorageKey) -> bool:
        if trace_queries:
            logger.debug(f"? {str(key)}")
        sql = """select blob_key from fs_blobs where blob_key = ?"""
        blob_value_ = self.fetchone(sql, (key,), desc=f"{key}/get")
        return blob_value_ is not None

    @track_time
    def keys0(self) -> Iterator[StorageKey]:
        sql = """
            select blob_key from fs_blobs
        """
        def _op() -> list[tuple[StorageKey]]:
            with self.cursor("keys0") as cur:
                cur.execute(sql)
                return cur.fetchall()

        rows = _run_with_sqlite_retry(_op)

        for row in rows:
            yield row[0]

    @track_time
    def keys0_match(self, wildcard: str) -> Iterator[StorageKey]:
        use_like = False
        if use_like:
            sql = """
                    select blob_key from fs_blobs where blob_key like ?
                """
            wildcard = wildcard.replace("*", "%")
        else:
            sql = """
                    select blob_key from fs_blobs where blob_key glob ? 
                """
        # something to try
        # language=sqlite
        __ = """
        
explain query plan select sum(1) from fs_blobs where blob_key like 'cm-args-%';
-- SCAN fs_blobs USING COVERING INDEX sqlite_autoindex_fs_blobs_1

explain query plan select sum(1) from fs_blobs where blob_key glob 'cm-args-*';
-- SEARCH fs_blobs USING COVERING INDEX sqlite_autoindex_fs_blobs_1 (blob_key>? AND blob_key<?)



-- 9 ms,
explain query plan select sum(1) from fs_blobs where blob_key glob 'cm-job-ct-mcdp_dp_tests-jobs_comptests-dp_pos-mbd_NWU_m-*';
-- 107 ms,
explain query plan select sum(1) from fs_blobs where blob_key like 'cm-job-ct-mcdp_dp_tests-jobs_comptests-dp_pos-mbd_NWU_m-%';

        
        
        """
        def _op() -> list[tuple[StorageKey]]:
            with self.cursor(f"keys_match/{wildcard}") as cur:
                cur.execute(sql, (wildcard,))
                return cur.fetchall()

        res = _run_with_sqlite_retry(_op)
        for row in res:
            yield row[0]

        # if extension is None:
        #     extension = self.file_extension
        # filename = self.filename_for_key("*", extension)
        # for x in glob(filename):
        #     # b = splitext(basename(x))[0]
        #     b = basename(x.replace(extension, ""))
        #     key = self.basename2key(b)
        #     yield key

    @track_time
    def keys(self) -> list[StorageKey]:
        # slow process
        found = sorted(list(self.keys0()))
        return found

    #
    # def reopen_after_fork(self) -> None:
    #     self.con = sqlite3.connect(self.fn)

    dangerous_chars = {"/": "CMSLASH", "..": "CMDOT", "~": "CMHOME"}

    def key2basename(self, key: str) -> str:
        """turns a key into a reasonable filename"""
        for char, replacement in self.dangerous_chars.items():
            key = key.replace(char, replacement)
        return key

    def basename2key(self, key: str) -> str:
        """Undoes key2basename"""
        for char, replacement in StorageFilesystem.dangerous_chars.items():
            key = key.replace(replacement, char)
        return key

    # def filename_for_key(self, key, extension=None) -> FilePath:
    #     """Returns the pickle storage filename corresponding to the job id"""
    #     if extension is None:
    #         extension = self.file_extension
    #     f = self.key2basename(key) + extension
    #     return join(self.basepath, f)


class StorageFilesystemSessionInterface(ABC):
    @abstractmethod
    def get_one(self, key: StorageKey) -> object:
        pass

    @abstractmethod
    def list_all_transform[X](
        self, my_x2key: Callable[[X], StorageKey], my_key2x: Callable[[StorageKey], X], pattern: str, /
    ) -> list[X]: ...

    @abstractmethod
    def sizeof(self, key: StorageKey) -> int: ...

    @abstractmethod
    def exists(self, key: StorageKey) -> bool: ...


class StorageFilesystemSession(StorageFilesystemSessionInterface):
    def __init__(self, db: StorageFilesystem, cursor: sqlite3.Cursor):
        self.db = db
        self.cursor = cursor

    def sizeof(self, key: StorageKey) -> int:
        sql = """
                   select length(blob_value) from fs_blobs where blob_key = ?
               """
        row = self._fetchone(sql, (key,), desc=f"{key}/sizeof")
        if row is None:
            raise KeyError(key)
        (res,) = row
        return res

    def exists(self, key: StorageKey) -> bool:
        sql = """select blob_key from fs_blobs where blob_key = ?"""
        blob_value_ = self._fetchone(sql, (key,), desc=f"{key}/get")
        return blob_value_ is not None

    def _fetchone(self, sql: str, args: TM[Any], *, desc: str | None = "") -> object:
        def _op() -> object:
            self.cursor.execute(sql, args)
            return self.cursor.fetchone()

        return _run_with_sqlite_retry(_op)

    def get_one(self, key: StorageKey) -> object:
        return get_one(self.cursor, key, self.db.method)

    def list_all_transform[X](
        self, my_x2key: Callable[[X], StorageKey], my_key2x: Callable[[StorageKey], X], pattern: str, /
    ) -> list[X]:
        ...

        pattern = my_x2key(pattern)  # type: ignore
        # language=sqlite
        sql = """
            select blob_key from fs_blobs where blob_key glob ? 
        """

        def _op() -> list[X]:
            self.cursor.execute(sql, (pattern,))
            return [my_key2x(row[0]) for row in self.cursor]

        return _run_with_sqlite_retry(_op)


def get_one(cursor: sqlite3.Cursor, key: StorageKey, method: str):
    if trace_queries:
        logger.debug("R %s" % str(key))

        # self.check_existence()
    sql = """
                 select blob_value from fs_blobs where blob_key = ?
          """

    def _op() -> tuple[bytes] | None:
        cursor.execute(sql, (key,))
        return cursor.fetchone()

    blob_value_ = _run_with_sqlite_retry(_op)
    if blob_value_ is None:
        raise KeyError(key)
    (data,) = blob_value_

    if method == "pickle":
        return pickle.loads(data)
    elif method == "dill":
        return dill.loads(data)  # type: ignore
    else:
        raise NotImplementedError(method)


def chmod_plus_x(filename: FilePath) -> None:
    st = os.stat(filename)
    os.chmod(filename, st.st_mode | stat.S_IEXEC)


def create_scripts(basepath: DirPath) -> None:
    filename2cmd = {
        "ls_failed": "ls failed",
        "why_failed": "why failed",
        "make_failed": "make failed",
        "remake": "remake",
        "why": "why",
        "cmake": "make",
        "parmake": "parmake",
        "rparmake": "rparmake",
        "rmake": "rmake",
        "clean": "clean",
        "ls": "ls",
        "stats": "stats",
        "gantt": "gantt",
        "details": "details",
        "invalidate": "invalidate",
    }
    for fn, cmd in filename2cmd.items():
        s = f'#!/bin/bash\ncompmake {basepath} -c "{cmd} $*"\n'
        f = joinf(basepath, fn)
        write_ustring_to_utf8_file(s, f, quiet=True)
        chmod_plus_x(f)

    s = f"#!/bin/bash\ncompmake {basepath} \n"
    f = joinf(basepath, "console")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)
    # s = f"#!/bin/bash\ncompmake {basepath} \n"
    # f = join(basepath, "compmake")
    # write_ustring_to_utf8_file(s, f, quiet=True)
    # chmod_plus_x(f)

    s = f'#!/bin/bash\ncompmake {basepath} -c "$*" \n'
    f = joinf(basepath, "cm")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)

    s = f"#!/bin/bash\ncompmake-profile {basepath} $* \n"
    f = joinf(basepath, "profile")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)

    s = f"#!/bin/bash\ncompmake-tracemalloc {basepath} $* \n"
    f = joinf(basepath, "tracemalloc")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)

    s = f"#!/bin/bash\nPYTHONOPTIMIZE=1 compmake-profile {basepath} $* \n"
    f = joinf(basepath, "profile-optimize")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)

    s = f"#!/bin/bash\nPYTHONOPTIMIZE=1 memray run compmake-profile {basepath} $* \n"
    f = joinf(basepath, "cm-memray")
    write_ustring_to_utf8_file(s, f, quiet=True)
    chmod_plus_x(f)
