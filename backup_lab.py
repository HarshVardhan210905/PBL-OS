"""Local database backup and recovery lab. Uses synthetic data only."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / '.local'
DATABASE = LOCAL / 'data' / 'library.db'
KEY = LOCAL / 'keys' / 'backup.key'
BACKUPS = LOCAL / 'backups'


def connect_readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def fingerprint(connection):
    """Hash a deterministic logical representation, including schema and rows."""
    schema = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    tables = connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    contents = {}
    counts = {}
    for (name,) in tables:
        quoted = '"' + name.replace('"', '""') + '"'
        rows = connection.execute('SELECT * FROM ' + quoted).fetchall()
        encoded = sorted(repr(row) for row in rows)
        contents[name] = encoded
        counts[name] = len(rows)
    payload = json.dumps([schema, contents], sort_keys=True).encode()
    return {'sha256': hashlib.sha256(payload).hexdigest(), 'rows': counts}


def inspect_database(path):
    connection = connect_readonly(path)
    try:
        connection.execute('BEGIN')
        integrity = connection.execute('PRAGMA integrity_check').fetchall()
        foreign_keys = connection.execute('PRAGMA foreign_key_check').fetchall()
        if integrity != [('ok',)] or foreign_keys:
            raise ValueError('Database integrity or foreign-key check failed')
        return fingerprint(connection)
    finally:
        connection.close()


def initialize(database=DATABASE, key=KEY):
    database, key = Path(database), Path(key)
    if database.exists() or key.exists():
        raise FileExistsError('Initialization requires new database and key paths')
    database.parent.mkdir(parents=True, exist_ok=True)
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open('xb') as stream:
        stream.write(Fernet.generate_key())
    connection = sqlite3.connect(database)
    try:
        connection.executescript('''
            PRAGMA foreign_keys=ON;
            CREATE TABLE students(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE books(id INTEGER PRIMARY KEY, title TEXT NOT NULL);
            CREATE TABLE loans(
                id INTEGER PRIMARY KEY,
                student_id INTEGER NOT NULL REFERENCES students(id),
                book_id INTEGER NOT NULL REFERENCES books(id),
                borrowed_on TEXT NOT NULL
            );
        ''')
        connection.executemany('INSERT INTO students VALUES (?, ?)',
                               [(i, f'Demo Student {i}') for i in range(1, 21)])
        connection.executemany('INSERT INTO books VALUES (?, ?)',
                               [(i, f'Sample Book {i}') for i in range(1, 31)])
        connection.executemany('INSERT INTO loans VALUES (?, ?, ?, ?)',
                               [(i, i, i, '2026-12-01') for i in range(1, 16)])
        connection.commit()
    finally:
        connection.close()
    return inspect_database(database)


def backup(database=DATABASE, key=KEY, directory=BACKUPS):
    started = time.perf_counter()
    cipher = Fernet(Path(key).read_bytes())
    source = connect_readonly(database)
    snapshot = sqlite3.connect(':memory:')
    try:
        source.backup(snapshot)
        baseline = fingerprint(snapshot)
        payload = snapshot.serialize()
    finally:
        snapshot.close()
        source.close()
    envelope = {
        'version': 1,
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'baseline': baseline,
        'database_hex': payload.hex(),
    }
    encrypted = cipher.encrypt(json.dumps(envelope).encode())
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
                               + '-' + uuid4().hex[:12] + '.backup')
    # Only encrypted bytes touch the backup directory. Rename publishes a complete file.
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(encrypted)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    result = {'backup': str(destination), 'baseline': baseline,
              'seconds': round(time.perf_counter() - started, 6),
              'encrypted_bytes': len(encrypted)}
    logging.info('Backup completed %s', destination.name)
    return result


def restore(archive, destination, key=KEY):
    started = time.perf_counter()
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError('Restore destination already exists')
    # Authenticate the complete backup before creating any recovery file.
    decrypted = Fernet(Path(key).read_bytes()).decrypt(Path(archive).read_bytes())
    envelope = json.loads(decrypted)
    if envelope['version'] != 1:
        raise ValueError('Unsupported backup version')
    snapshot = sqlite3.connect(':memory:')
    try:
        snapshot.deserialize(bytes.fromhex(envelope['database_hex']))
        if snapshot.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Recovered database failed integrity check')
        if snapshot.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Recovered database contains invalid references')
        actual = fingerprint(snapshot)
        if actual != envelope['baseline']:
            raise ValueError('Recovered database does not match the backup baseline')
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents a concurrent restore overwriting an existing file.
        with destination.open('xb') as stream:
            try:
                stream.write(snapshot.serialize())
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                destination.unlink(missing_ok=True)
                raise
    finally:
        snapshot.close()
    logging.info('Restore completed %s', destination.name)
    return {'destination': str(destination), 'verified': actual,
            'backup_created_utc': envelope['created_utc'],
            'seconds': round(time.perf_counter() - started, 6)}


def demo():
    """Every execution creates an isolated lab and records real observed results."""
    lab = LOCAL / 'demo' / uuid4().hex
    database, key = lab / 'data' / 'library.db', lab / 'keys' / 'backup.key'
    original = initialize(database, key)
    saved = backup(database, key, lab / 'backups')
    with sqlite3.connect(database) as connection:
        connection.execute('DELETE FROM loans WHERE id <= 5')
    damaged = inspect_database(database)
    recovered = restore(saved['backup'], lab / 'recovered.db', key)
    checks = []
    checks.append({'test': 'Restore matches original schema and data',
                   'passed': recovered['verified'] == original})
    wrong_key = lab / 'keys' / 'wrong.key'
    wrong_key.write_bytes(Fernet.generate_key())
    corrupted = lab / 'corrupted.backup'
    token = bytearray(Path(saved['backup']).read_bytes())
    token[len(token) // 2] ^= 1
    corrupted.write_bytes(token)
    cases = [('Wrong key rejected', saved['backup'], wrong_key, InvalidToken),
             ('Corruption rejected', corrupted, key, InvalidToken)]
    for label, archive, selected_key, expected in cases:
        target = lab / (uuid4().hex + '.db')
        try:
            restore(archive, target, selected_key)
            passed = False
        except expected:
            passed = not target.exists()
        checks.append({'test': label + ' without recovery file', 'passed': passed})
    try:
        restore(saved['backup'], lab / 'recovered.db', key)
        protected = False
    except FileExistsError:
        protected = inspect_database(lab / 'recovered.db') == original
    checks.append({'test': 'Existing recovery database protected', 'passed': protected})
    with sqlite3.connect(database) as connection:
        connection.execute("INSERT INTO books VALUES (31, 'Added after backup')")
    checks.append({'test': 'Post-backup record is absent from recovery',
                   'passed': inspect_database(database)['rows']['books'] == 31
                   and recovered['verified']['rows']['books'] == 30})
    result = {'run_utc': datetime.now(timezone.utc).isoformat(),
              'scenario': 'Synthetic library database, five loan records deleted',
              'original': original, 'after_deletion': damaged,
              'backup': saved, 'restore': recovered, 'checks': checks,
              'all_passed': all(check['passed'] for check in checks)}
    evidence = ROOT / 'evidence'
    evidence.mkdir(exist_ok=True)
    (evidence / 'latest-demo.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['init', 'backup', 'restore', 'verify', 'demo'])
    parser.add_argument('--database', type=Path, default=DATABASE)
    parser.add_argument('--key', type=Path, default=KEY)
    parser.add_argument('--directory', type=Path, default=BACKUPS)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--destination', type=Path)
    args = parser.parse_args()
    LOCAL.mkdir(exist_ok=True)
    logging.basicConfig(filename=LOCAL / 'operations.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    try:
        if args.command == 'init':
            result = initialize(args.database, args.key)
        elif args.command == 'backup':
            result = backup(args.database, args.key, args.directory)
        elif args.command == 'restore':
            if not args.archive or not args.destination:
                parser.error('restore requires --archive and --destination')
            result = restore(args.archive, args.destination, args.key)
        elif args.command == 'verify':
            result = inspect_database(args.database)
        else:
            result = demo()
        print(json.dumps(result, indent=2))
        if result.get('all_passed') is False:
            raise SystemExit(1)
    except (OSError, ValueError, sqlite3.Error, InvalidToken, KeyError) as error:
        message = 'Backup authentication failed (wrong key or modified file)' if isinstance(error, InvalidToken) else str(error)
        logging.error('%s failed: %s', args.command, message)
        parser.exit(1, message + '\n')


if __name__ == '__main__':
    main()
