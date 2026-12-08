import {loadPyodide} from 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/pyodide.mjs';
const PYODIDE_URL = 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/';
let runtime;
self.onmessage = async ({data}) => {
  try {
    if (data.action === 'load') {
      runtime = await loadPyodide({indexURL: PYODIDE_URL});
      self.postMessage({progress:'Loading encryption tools…'});
      await runtime.loadPackage(['cryptography', 'sqlite3']);
      for (const file of ['backup_lab.py','bridge.py']) {
        const response = await fetch(file);
        if (!response.ok) throw new Error(`Could not load ${file}`);
        runtime.FS.writeFile(`/home/pyodide/${file}`, await response.text());
      }
      await runtime.runPythonAsync('import sys\nsys.path.insert(0, "/home/pyodide")\nfrom bridge import dispatch');
      const result = JSON.parse(await runtime.runPythonAsync('dispatch("reset")'));
      self.postMessage({result, action:'load'});
    } else {
      runtime.globals.set('requested_action',data.action);
      const result = JSON.parse(await runtime.runPythonAsync('dispatch(requested_action)'));
      self.postMessage({result, action:data.action});
    }
  } catch (error) {
    self.postMessage({error:String(error.message || error), action:data.action});
  }
};
