import backup_lab as lab
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

session = None
saved = None
recovered = None

def state():
    return {'live': lab.inspect_database(session / 'library.db'),
            'saved': saved, 'recovered': recovered}

def dispatch(action):
    global session, saved, recovered
    if action == 'reset':
        import shutil
        if session is not None:
            shutil.rmtree(session)
        session = Path('/home/pyodide/sessions') / uuid4().hex
        lab.initialize(session / 'library.db', session / 'keys/backup.key')
        saved = recovered = None
    elif action == 'backup':
        saved = lab.backup(session / 'library.db', session / 'keys/backup.key', session / 'backups')
        recovered = None
    elif action == 'delete':
        if saved is None:
            raise ValueError('Create a backup first')
        with sqlite3.connect(session / 'library.db') as connection:
            connection.execute('DELETE FROM loans WHERE id <= 5')
    elif action == 'restore':
        if saved is None:
            raise ValueError('Create a backup first')
        recovered = lab.restore(saved['backup'], session / (uuid4().hex + '.db'), session / 'keys/backup.key')
    elif action == 'tests':
        result = lab.demo()
        import shutil
        shutil.rmtree(lab.LOCAL / 'demo')
        return json.dumps({'tests': result})
    else:
        raise ValueError('Unknown action')
    return json.dumps(state())
