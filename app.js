const byId = id => document.getElementById(id);
let worker, state, results, busy = true;
const buttons = ['reset','backup','delete','restore','tests'];
function controls() {
  for (const id of buttons) byId(id).disabled = busy || !state;
  byId('delete').disabled = busy || !state?.saved || state.live.rows.loans <= 10;
  byId('restore').disabled = busy || !state?.saved;
  byId('download').disabled = busy || !results;
}
function render() {
  for (const name of ['students','books','loans']) byId(name).textContent = state.live.rows[name];
  byId('loanHint').textContent = state.live.rows.loans === 15 ? 'Original dataset intact' : '5 records deleted';
  byId('backupInfo').textContent = state.saved ? `${state.saved.encrypted_bytes.toLocaleString()} encrypted bytes · ${(state.saved.seconds * 1000).toFixed(2)} ms` : 'No backup yet';
  byId('deleteInfo').textContent = state.live.rows.loans === 10 ? 'Five loan records removed' : state.saved ? 'Backup available for recovery' : 'Create a backup first';
  byId('recovered').textContent = state.recovered?.verified.rows.loans ?? '—';
  byId('restoreInfo').textContent = state.recovered ? `Verified recovery · ${(state.recovered.seconds * 1000).toFixed(2)} ms` : 'No recovery yet';
  byId('baseline').textContent = state.saved?.baseline.sha256 ?? 'Not captured';
  byId('digest').textContent = state.recovered?.verified.sha256 ?? 'Not recovered';
  byId('match').textContent = state.recovered ? (state.recovered.verified.sha256 === state.saved.baseline.sha256 ? 'Fingerprint matched. Schema and records agree with the saved snapshot.' : 'Fingerprint mismatch. Review the results.') : 'Restore a backup to compare the original and recovered contents.';
}
function start() {
  worker?.terminate();
  worker = new Worker('worker.js', {type:'module'});
  state = null; busy = true; controls();
  byId('retry').hidden = true;
  byId('status').textContent = 'Loading Python and encryption tools…';
  byId('status').parentElement.classList.remove('error');
  worker.onmessage = ({data}) => {
    if (data.progress) { byId('status').textContent = data.progress; return; }
    busy = false;
    if (data.error) {
      byId('status').textContent = 'Operation failed. ' + data.error;
      byId('status').parentElement.classList.add('error');
      byId('retry').hidden = !!state;
    } else {
      byId('status').parentElement.classList.remove('error');
      if (data.result.tests) {
        results = data.result.tests;
        const labels = byId('checks').querySelectorAll('li span');
        results.checks.forEach((check,i) => {labels[i].textContent=check.passed?'Passed':'Failed'; labels[i].className=check.passed?'pass':'fail';});
        byId('status').textContent = results.all_passed ? 'All five security checks passed in this browser.' : 'Some checks failed. Download the results for details.';
      } else {
        state = data.result; render();
        byId('status').textContent = data.action === 'load' ? 'Ready. Create your first encrypted backup.' : 'Operation completed. Your session is ready.';
      }
    }
    controls();
  };
  worker.onerror = () => { busy=false; byId('status').textContent='Python could not start. Check your connection and retry.';byId('retry').hidden=false;controls(); };
  worker.postMessage({action:'load'});
}
for (const id of buttons) byId(id).addEventListener('click', () => {
  busy=true;controls();byId('status').textContent='Running '+id+'…';worker.postMessage({action:id});
});
byId('retry').addEventListener('click',start);
byId('download').addEventListener('click', () => {
  const url=URL.createObjectURL(new Blob([JSON.stringify(results,null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='recovery-lab-results.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
start();
