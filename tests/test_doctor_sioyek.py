"""Run with python -m unittest discover -s tests."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dlm import doctor
from dlm.readers.sioyek import SioyekReader


class SioyekDatabaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'shared #1.db'

    def create_db(self, populated=False):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE highlights (id INTEGER, document_path TEXT, desc TEXT, type CHAR)')
        if populated:
            con.execute("INSERT INTO highlights VALUES (1, 'hash', 'text', 'a')")
        con.commit()
        con.close()

    def run_check(self):
        with patch('dlm.readers.get_reader', return_value=SioyekReader(shared_db=str(self.db))), \
             patch.object(doctor, 'check') as report:
            doctor._check_sioyek_database()
        return report.call_args.args

    def test_missing_db_fails_without_creating_file_and_suggests_candidates(self):
        with patch.object(doctor, '_sioyek_db_candidates', return_value=[Path('/existing/shared.db')]):
            result = self.run_check()
        self.assertEqual(result[1], 'fail')
        self.assertIn('/existing/shared.db', result[3])
        self.assertFalse(self.db.exists())

    def test_empty_db_warns(self):
        self.create_db()
        result = self.run_check()
        self.assertEqual(result[1], 'warn')
        self.assertIn('no highlights', result[2])

    def test_populated_db_passes_without_modification(self):
        self.create_db(populated=True)
        before = self.db.read_bytes()
        result = self.run_check()
        self.assertEqual(result[1], 'ok')
        self.assertIn('1 highlights', result[2])
        self.assertEqual(self.db.read_bytes(), before)

    def test_local_db_schema_fails(self):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE document_hash (path TEXT, hash TEXT)')
        con.close()
        self.assertEqual(self.run_check()[1], 'fail')

    def test_missing_extraction_column_fails(self):
        con = sqlite3.connect(self.db)
        con.execute('CREATE TABLE highlights (id INTEGER, document_path TEXT)')
        con.close()
        self.assertEqual(self.run_check()[1], 'fail')

    def test_corrupt_db_fails(self):
        self.db.write_text('not a database')
        self.assertEqual(self.run_check()[1], 'fail')

    def test_permission_error_fails(self):
        self.create_db()
        with patch.object(doctor.sqlite3, 'connect', side_effect=sqlite3.OperationalError('unable to open database file')):
            self.assertEqual(self.run_check()[1], 'fail')

    def test_other_reader_skips_db_check(self):
        with patch('dlm.readers.get_reader', return_value=object()), patch.object(doctor, 'check') as report:
            doctor._check_sioyek_database()
        report.assert_not_called()

    def test_discovers_appimage_and_xdg_candidates(self):
        home = Path(self.temp.name)
        appimage = home / '.config/.local/share/Sioyek/shared.db'
        xdg = home / 'custom-data/sioyek/shared.db'
        for p in (appimage, xdg):
            p.parent.mkdir(parents=True)
            p.touch()
        with patch.object(doctor.Path, 'home', return_value=home), \
             patch.dict('os.environ', {'XDG_DATA_HOME': str(home / 'custom-data'), 'XDG_CONFIG_HOME': str(home / '.config')}):
            self.assertEqual(set(doctor._sioyek_db_candidates()), {appimage, xdg})

    def test_check_is_registered(self):
        self.assertIn(doctor._check_sioyek_database, doctor.CHECKS)
