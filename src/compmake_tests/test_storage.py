import multiprocessing
import sqlite3
import tempfile
from collections.abc import Iterator
from typing import cast

from zuper_commons.fs import DirPath
from zuper_commons.test_utils import my_assert
from zuper_commons.test_utils import my_assert_equal
from zuper_commons.text import wildcard_to_regexp

from compmake import StorageFilesystem
from compmake import StorageKey
from compmake.filesystem import SQLITE_CONNECT_TIMEOUT_SECONDS
from compmake.filesystem import SQLITE_WAL_AUTOCHECKPOINT_PAGES
from compmake.filesystem import _run_with_sqlite_retry

from .utils import Env
from .utils import run_with_env


@run_with_env
async def test_exists1(env: Env) -> None:
    key = cast(StorageKey, "not-existent")
    my_assert(key not in env.db)


@run_with_env
async def test_exists2(env: Env) -> None:
    k = cast(StorageKey, "ciao")
    v = {"complex": 123}
    db = env.db
    # if k in db:
    #     del db[k]
    assert not (k in db)
    db[k] = v
    assert k in db
    del db[k]
    assert not (k in db)
    db[k] = v
    del db[k]
    assert not (k in db)


@run_with_env
async def test_search(env: Env) -> None:
    db = env.db

    def search(pattern: str) -> Iterator[str]:
        r = wildcard_to_regexp(pattern)
        for k in db.keys0():
            if r.match(k):
                yield k

    my_assert_equal([], list(search("*")))
    k1 = cast(StorageKey, "key1")
    k2 = cast(StorageKey, "key2")
    db[k1] = 1
    db[k2] = 1
    my_assert_equal([], list(search("ciao*")))
    my_assert_equal(["key1"], list(search("key1")))
    my_assert_equal(["key1"], list(search("*1")))
    my_assert_equal([], list(search("d*1")))


def _mp_storage_worker(basepath: str, worker_id: int, count: int) -> None:
    """Open StorageFilesystem concurrently on a shared DB and perform interleaved writes, reads, and deletes."""
    # Each worker opens its own connection against the same SQLite path (including cold-start creation).
    db = StorageFilesystem(cast(DirPath, basepath), compress=True)
    try:
        for i in range(count):
            key = cast(StorageKey, f"w{worker_id}-k{i}")
            db[key] = {"worker": worker_id, "idx": i}
            # Read back the key just written to exercise concurrent read+write snapshots.
            got = db[key]
            my_assert_equal(got, {"worker": worker_id, "idx": i})
            # Exercise concurrent deletes on temporary keys.
            if i % 5 == 0:
                tmp_key = cast(StorageKey, f"w{worker_id}-tmp-{i}")
                db[tmp_key] = i
                del db[tmp_key]
    finally:
        db.close()


@run_with_env
async def test_sqlite_wal_and_autocommit_configured(env: Env) -> None:
    """Verify StorageFilesystem enables WAL mode, NORMAL sync, short C busy_timeout, autocheckpoint, and autocommit (MCDP-1674)."""
    # Autocommit avoids implicit DEFERRED transactions that fail immediately on read->write upgrade.
    my_assert_equal(env.db.con.isolation_level, None)
    # Query active SQLite PRAGMAs on the opened connection.
    journal_mode = env.db.con.execute("PRAGMA journal_mode").fetchone()[0]
    synchronous = env.db.con.execute("PRAGMA synchronous").fetchone()[0]
    busy_timeout = env.db.con.execute("PRAGMA busy_timeout").fetchone()[0]
    autocheckpoint = env.db.con.execute("PRAGMA wal_autocheckpoint").fetchone()[0]
    my_assert_equal(str(journal_mode).lower(), "wal")
    # PRAGMA synchronous = NORMAL reports integer 1.
    my_assert_equal(synchronous, 1)
    my_assert_equal(busy_timeout, int(SQLITE_CONNECT_TIMEOUT_SECONDS * 1000))
    my_assert_equal(autocheckpoint, SQLITE_WAL_AUTOCHECKPOINT_PAGES)


def test_sqlite_retry_recovers_from_transient_lock() -> None:
    """Verify _run_with_sqlite_retry retries transient lock errors and propagates non-lock errors (MCDP-1674)."""
    attempts = 0

    def _flaky_op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    # Transient lock errors should be retried until success.
    my_assert_equal(_run_with_sqlite_retry(_flaky_op), "ok")
    my_assert_equal(attempts, 3)

    # Non-lock OperationalErrors must propagate immediately without retrying.
    non_lock_attempts = 0

    def _non_lock_op() -> None:
        nonlocal non_lock_attempts
        non_lock_attempts += 1
        raise sqlite3.OperationalError("no such table: missing_table")

    raised = False
    try:
        _run_with_sqlite_retry(_non_lock_op)
    except sqlite3.OperationalError:
        raised = True
    my_assert(raised)
    my_assert_equal(non_lock_attempts, 1)


def test_multiprocess_concurrent_init_and_rw() -> None:
    """Stress-test concurrent cold DB creation and parallel read/write/delete across 6 processes (MCDP-1674)."""
    ctx = multiprocessing.get_context("spawn")
    n_workers = 6
    n_writes = 80
    with tempfile.TemporaryDirectory(prefix="compmake-wal-mp-") as tmpdir:
        # Start all workers simultaneously on an uninitialized database directory.
        procs = [ctx.Process(target=_mp_storage_worker, args=(tmpdir, wid, n_writes)) for wid in range(n_workers)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
            my_assert_equal(p.exitcode, 0)

        # Verify every worker's persistent keys survived with exact values and temp keys were deleted.
        db = StorageFilesystem(cast(DirPath, tmpdir), compress=True)
        try:
            for wid in range(n_workers):
                for i in range(n_writes):
                    key = cast(StorageKey, f"w{wid}-k{i}")
                    my_assert_equal(db[key], {"worker": wid, "idx": i})
                    if i % 5 == 0:
                        tmp_key = cast(StorageKey, f"w{wid}-tmp-{i}")
                        my_assert(tmp_key not in db)
        finally:
            db.close()
