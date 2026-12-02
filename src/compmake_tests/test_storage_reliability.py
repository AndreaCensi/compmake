"""
Reliability, concurrency, and performance tests for compmake's SQLite StorageFilesystem (MCDP-1674).

These tests pin the concrete failure modes surfaced by adversarial review and multi-process stress testing:
1. Lost parent-dependency updates in db_job_add_parent_relation under parallel rparmake dynamic definers.
2. Missing MVCC snapshot isolation in StorageFilesystem.session() under concurrent writes/deletes.
3. Unbounded lock wait (timeout * retries multiplier) vs strict wall-clock deadline under real SQLite lock contention.
4. Read-only database inspection failing when __init__ unconditionally runs WAL/DDL/script writes.
5. Broken StorageFilesystem.__repr__ and missing context-manager lifecycle.
6. Multi-MB write throughput and clean WAL checkpointing on close() across the autocheckpoint threshold.
7. Silent corruption hazard when a forked child process uses an inherited StorageFilesystem connection.
"""

import multiprocessing
import os
import sqlite3
import stat
import tempfile
import threading
import time
from typing import cast

from zuper_commons.fs import DirPath
from zuper_commons.test_utils import my_assert
from zuper_commons.test_utils import my_assert_equal

from compmake import CMJobID
from compmake import Job
from compmake import StorageFilesystem
from compmake import StorageKey
from compmake import get_job
from compmake.storage import db_job_add_parent_relation
from compmake.storage import set_job


def _parent_relation_worker(basepath: str, child_id: str, group: int, per_group: int) -> None:
    """Concurrently add per_group parent edges to the same child Job via db_job_add_parent_relation."""
    db = StorageFilesystem(cast(DirPath, basepath), compress=True)
    try:
        for k in range(per_group):
            parent_id = cast(CMJobID, f"leaf-{group}-{k}")
            db_job_add_parent_relation(cast(CMJobID, child_id), parent_id, db=db)
    finally:
        db.close()


def test_shared_parent_relation_no_lost_updates_multiprocess() -> None:
    """Parallel workers calling db_job_add_parent_relation on the same child job must never lose parent edges (MCDP-1674)."""
    ctx = multiprocessing.get_context("spawn")
    n_groups = 12
    per_group = 25
    child_id = cast(CMJobID, "shared_seed")
    with tempfile.TemporaryDirectory(prefix="compmake-rmw-") as tmpdir:
        base = cast(DirPath, tmpdir)
        # Seed a single shared child Job in the database.
        db_init = StorageFilesystem(base, compress=True)
        try:
            job = Job(
                job_id=child_id,
                children=set(),
                parents=set(),
                command_desc="seed",
                needs_context=False,
                defined_by=[cast(CMJobID, "root")],
                pickle_main_context={"main_module": "__main__", "main_path": tmpdir},
                tags={},
                is_async=False,
                needs_sti=False,
                needs_ti=False,
                dynamic_children={},
            )
            set_job(child_id, job, db=db_init)
        finally:
            db_init.close()

        # Hammer db_job_add_parent_relation on the same child_id from 12 concurrent processes.
        procs = [
            ctx.Process(target=_parent_relation_worker, args=(tmpdir, child_id, g, per_group)) for g in range(n_groups)
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
            my_assert_equal(p.exitcode, 0)

        # Every single parent edge across all 12 workers must be present (0 lost updates).
        db_check = StorageFilesystem(base, compress=True)
        try:
            seed_job = get_job(child_id, db_check)
            expected_parents = {cast(CMJobID, f"leaf-{g}-{k}") for g in range(n_groups) for k in range(per_group)}
            my_assert_equal(len(seed_job.parents), len(expected_parents))
            my_assert_equal(seed_job.parents, expected_parents)
        finally:
            db_check.close()


def test_session_snapshot_isolation_during_concurrent_writes() -> None:
    """StorageFilesystem.session() must present a consistent WAL snapshot while another connection mutates the DB."""
    with tempfile.TemporaryDirectory(prefix="compmake-snap-") as tmpdir:
        base = cast(DirPath, tmpdir)
        k_mut = cast(StorageKey, "k-mut")
        k_del = cast(StorageKey, "k-del")
        k_new = cast(StorageKey, "k-new")

        # Seed initial state through one connection.
        writer = StorageFilesystem(base, compress=True)
        reader = StorageFilesystem(base, compress=True)
        try:
            writer[k_mut] = "v1"
            writer[k_del] = "keep-in-snapshot"

            # Open a read session and read k_mut to establish the snapshot.
            with reader.session() as sess:
                my_assert_equal(sess.get_one(k_mut), "v1")

                # Mutate, delete, and insert from the concurrent writer connection.
                writer[k_mut] = "v2"
                del writer[k_del]
                writer[k_new] = "added-after-snapshot"

                # Inside the same session, reads must still observe the pre-mutation snapshot.
                my_assert_equal(sess.get_one(k_mut), "v1")
                my_assert(sess.exists(k_del))
                my_assert(not sess.exists(k_new))

            # After the session closes, a fresh read observes the committed updates.
            my_assert_equal(reader[k_mut], "v2")
            my_assert(k_del not in reader)
            my_assert_equal(reader[k_new], "added-after-snapshot")
        finally:
            reader.close()
            writer.close()


def test_lock_contention_bounded_timeout_and_recovery() -> None:
    """A real SQLite exclusive lock must either recover cleanly when released or fail within a bounded wall-clock cap."""
    with tempfile.TemporaryDirectory(prefix="compmake-lock-") as tmpdir:
        base = cast(DirPath, tmpdir)
        # Configure a short 1.2s wall-clock lock budget so exhaustion is fast and deterministic.
        db = StorageFilesystem(base, compress=True, lock_timeout_seconds=1.2)
        blocker = sqlite3.connect(db.fn, timeout=0.1, isolation_level=None, check_same_thread=False)
        try:
            # Case 1: transient lock released after 0.25s -> write succeeds cleanly.
            blocker.execute("BEGIN EXCLUSIVE")
            blocker.execute("INSERT OR REPLACE INTO fs_blobs(blob_key, blob_value) VALUES ('blk', X'00')")

            def _release_soon() -> None:
                time.sleep(0.25)
                blocker.execute("COMMIT")

            t_rel = threading.Thread(target=_release_soon, daemon=True)
            t_rel.start()
            k_ok = cast(StorageKey, "after-release")
            db[k_ok] = "recovered"
            t_rel.join(timeout=5.0)
            my_assert_equal(db[k_ok], "recovered")

            # Case 2: persistent exclusive lock -> must fail within bounded wall time (not 8x multiplied).
            blocker.execute("BEGIN EXCLUSIVE")
            blocker.execute("INSERT OR REPLACE INTO fs_blobs(blob_key, blob_value) VALUES ('blk2', X'01')")
            t0 = time.monotonic()
            raised_locked = False
            try:
                db[cast(StorageKey, "will-timeout")] = "nope"
            except sqlite3.OperationalError:
                raised_locked = True
            elapsed = time.monotonic() - t0
            blocker.execute("ROLLBACK")

            # Must raise OperationalError and respect the wall-clock cap (< 4.0s for a 1.2s budget).
            my_assert(raised_locked)
            my_assert(elapsed >= 0.8)
            my_assert(elapsed < 4.0)
        finally:
            blocker.close()
            db.close()


def test_readonly_database_open_and_read() -> None:
    """Opening a chmod-readonly database directory with read_only=True must succeed without writing WAL/DDL/scripts."""
    with tempfile.TemporaryDirectory(prefix="compmake-ro-") as tmpdir:
        base = cast(DirPath, tmpdir)
        k1 = cast(StorageKey, "ro-key")
        # Create and cleanly close (checkpointing WAL) so the DB can be read without write permissions.
        db_rw = StorageFilesystem(base, compress=True)
        db_rw[k1] = {"answer": 123}
        db_rw.close()

        # Make the database file and directory read-only.
        db_file = os.path.join(tmpdir, "db.sqlite")
        os.chmod(db_file, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.chmod(tmpdir, stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
        try:
            with StorageFilesystem(base, compress=True, read_only=True) as db_ro:
                my_assert_equal(db_ro[k1], {"answer": 123})
                my_assert(k1 in db_ro)
                my_assert_equal(list(db_ro.keys0_match("ro-*")), [k1])
        finally:
            # Restore write permissions so TemporaryDirectory cleanup succeeds.
            os.chmod(tmpdir, stat.S_IRWXU)
            os.chmod(db_file, stat.S_IRUSR | stat.S_IWUSR)


def test_storage_repr_and_context_manager() -> None:
    """StorageFilesystem.__repr__ must not raise AttributeError and must support the context-manager protocol."""
    with tempfile.TemporaryDirectory(prefix="compmake-repr-") as tmpdir:
        base = cast(DirPath, tmpdir)
        with StorageFilesystem(base, compress=True) as db:
            rep = repr(db)
            my_assert(isinstance(rep, str))
            my_assert(db.basepath in rep)
            db[cast(StorageKey, "ctx-key")] = "ok"
            my_assert_equal(db[cast(StorageKey, "ctx-key")], "ok")


def _volume_worker(basepath: str, wid: int, n_keys: int, payload_size: int) -> None:
    """Write n_keys blobs of payload_size bytes concurrently to exceed the 1000-page WAL autocheckpoint threshold."""
    payload = bytes([wid % 251]) * payload_size
    with StorageFilesystem(cast(DirPath, basepath), compress=True) as db:
        for i in range(n_keys):
            db[cast(StorageKey, f"vol-{wid}-{i}")] = payload


def test_write_throughput_and_wal_checkpoint_under_volume() -> None:
    """Writing ~16 MB across 4 processes must finish quickly, preserve all blobs, and truncate WAL on clean close."""
    ctx = multiprocessing.get_context("spawn")
    n_workers = 4
    n_keys = 250
    payload_size = 16_384  # 4 * 250 * 16 KB = ~16 MB (> 4 MB 1000-page WAL autocheckpoint threshold)
    with tempfile.TemporaryDirectory(prefix="compmake-vol-") as tmpdir:
        t0 = time.monotonic()
        procs = [ctx.Process(target=_volume_worker, args=(tmpdir, w, n_keys, payload_size)) for w in range(n_workers)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=60)
            my_assert_equal(p.exitcode, 0)
        elapsed = time.monotonic() - t0
        # 1,000 x 16 KB writes in WAL+NORMAL must stay well below 20s (old DELETE+FULL takes much longer under contention).
        my_assert(elapsed < 20.0)

        # Verify all 1,000 keys survived intact and clean close checkpoints/truncates the WAL file.
        with StorageFilesystem(cast(DirPath, tmpdir), compress=True) as db:
            keys = list(db.keys0_match("vol-*"))
            my_assert_equal(len(keys), n_workers * n_keys)
            my_assert_equal(db[cast(StorageKey, "vol-0-0")], bytes([0]) * payload_size)
            my_assert_equal(db[cast(StorageKey, f"vol-{n_workers - 1}-{n_keys - 1}")], bytes([(n_workers - 1) % 251]) * payload_size)

        wal_path = os.path.join(tmpdir, "db.sqlite-wal")
        # After all connections cleanly close, WAL should be truncated to 0 bytes (or removed by SQLite).
        wal_size = os.path.getsize(wal_path) if os.path.exists(wal_path) else 0
        my_assert_equal(wal_size, 0)


def test_fork_pid_guard_rejects_inherited_connection() -> None:
    """A forked child process attempting to use an inherited StorageFilesystem must fail loudly instead of corrupting locks."""
    if not hasattr(os, "fork"):
        return
    with tempfile.TemporaryDirectory(prefix="compmake-fork-") as tmpdir:
        base = cast(DirPath, tmpdir)
        db = StorageFilesystem(base, compress=True)
        try:
            db[cast(StorageKey, "parent-key")] = 1
            pid = os.fork()
            if pid == 0:
                # Child must get a RuntimeError when touching the inherited parent StorageFilesystem.
                try:
                    _ = db[cast(StorageKey, "parent-key")]
                except RuntimeError:
                    os._exit(0)
                except BaseException:
                    os._exit(2)
                os._exit(1)
            else:
                _, status = os.waitpid(pid, 0)
                my_assert(os.WIFEXITED(status))
                my_assert_equal(os.WEXITSTATUS(status), 0)
        finally:
            db.close()
