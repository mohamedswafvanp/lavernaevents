"""Phase 5C: a real encrypted backup and restore with pg_dump, gpg and pg_restore.

Runs only on PostgreSQL with the client tools and gpg installed (the CI
Postgres job, or the throwaway local server: see common/test_postgres_only.py);
skipped otherwise. The "bucket" is a temporary folder.
"""

import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import psycopg2
from django.db import connection
from django.test import TransactionTestCase

from common import backups
from common.test_backups import export_public, make_cfg, new_keyring
from users.models import User


class RealBackupRestoreTests(TransactionTestCase):
    def setUp(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL only")

        for tool in ("gpg", "pg_dump", "pg_restore"):
            if shutil.which(tool) is None:
                self.skipTest(f"{tool} is not installed")

        self.private = new_keyring("backup@laverna.test")
        self.public = export_public(self.private, "backup@laverna.test")
        self.bucket = Path(tempfile.mkdtemp())

        for path in (self.private, self.public, self.bucket):
            self.addCleanup(shutil.rmtree, path, True)

        self.target = "restore_check_" + os.urandom(3).hex()
        params = backups.db_params()
        self.admin = dict(host=params["host"], port=params["port"], user=params["user"], password=params["password"], dbname="postgres")
        self.addCleanup(self.drop_target)

    def sql(self, statement, dbname="postgres"):
        connection_ = psycopg2.connect(**{**self.admin, "dbname": dbname})
        connection_.autocommit = True

        try:
            with connection_.cursor() as cursor:
                cursor.execute(statement)
        finally:
            connection_.close()

    def drop_target(self):
        try:
            self.sql(f'DROP DATABASE IF EXISTS "{self.target}"')
        except Exception:  # noqa: BLE001
            pass

    def test_backup_then_restore_into_a_new_database_has_the_same_data(self):
        for number in range(3):
            User.objects.create_user(mobile_number=f"90000090{number:02d}", email=f"b{number}@x.test", full_name=f"Person {number}", password="Strong@Pass91")

        result = backups.create_backup(make_cfg(local_dir=str(self.bucket), gnupg_home=self.public))

        # The stored file is encrypted: none of the data is readable in it.
        blob = (self.bucket / result["key"]).read_bytes()
        self.assertNotIn(b"Person 1", blob)
        self.assertNotIn(b"PGDMP", blob)

        self.sql(f'CREATE DATABASE "{self.target}"')
        backups.restore_backup(result["key"], target_db=self.target, cfg=make_cfg(local_dir=str(self.bucket), gnupg_home=self.private))

        params = backups.db_params()
        restored = psycopg2.connect(host=params["host"], port=params["port"], user=params["user"], password=params["password"], dbname=self.target)

        try:
            with restored.cursor() as cursor:
                cursor.execute("SELECT full_name FROM users ORDER BY full_name")
                names = [row[0] for row in cursor.fetchall()]
                cursor.execute("SELECT count(*) FROM django_migrations")
                migrations = cursor.fetchone()[0]
        finally:
            restored.close()

        self.assertEqual(names, ["Person 0", "Person 1", "Person 2"])
        self.assertGreater(migrations, 20)

    def test_restoring_into_a_database_that_already_has_tables_is_refused(self):
        result = backups.create_backup(make_cfg(local_dir=str(self.bucket), gnupg_home=self.public))
        self.sql(f'CREATE DATABASE "{self.target}"')
        self.sql("CREATE TABLE already_here (id int)", dbname=self.target)

        with self.assertRaises(backups.BackupError):
            backups.restore_backup(result["key"], target_db=self.target, cfg=make_cfg(local_dir=str(self.bucket), gnupg_home=self.private))

    def test_the_public_key_alone_cannot_restore(self):
        result = backups.create_backup(make_cfg(local_dir=str(self.bucket), gnupg_home=self.public))
        self.sql(f'CREATE DATABASE "{self.target}"')

        with self.assertRaises(backups.BackupError):
            backups.restore_backup(result["key"], target_db=self.target, cfg=make_cfg(local_dir=str(self.bucket), gnupg_home=self.public))
