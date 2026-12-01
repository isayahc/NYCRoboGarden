const $ = id => document.getElementById(id);
let latest, lastFrame = 0, revision, bedRevision;
let selected = localStorage.getItem('garden-rover-selection') || 'garden-rover';
const pending = new Set(), drafts = new Map();
const active = task => task && ['starting','running'].includes(task.status);

const member = () => latest?.machines?.find(machine => machine.machine_id === selected) || latest;
function saveDraft() { drafts.set(selected, {goal:$('goal').value, model:$('model').value}); }
function selectMachine(id) {
  if (id === selected || !latest?.machines?.some(machine => machine.machine_id === id)) return;
  saveDraft(); selected=id; localStorage.setItem('garden-rover-selection',id);
  $('machine').value=id;
  const draft=drafts.get(id), state=member();
  $('goal').value=draft?.goal || (active(state?.task) ? state.task.goal : '');
  $('model').value=draft?.model || '';
  $('error').textContent='';
  window.dispatchEvent(new CustomEvent('garden-select',{detail:id}));
  render();
}

function render() {
  $('camera-machine').value = selected;
  $('activity-rover').textContent = selected === 'garden-rover-2' ? 'Blue' : 'Amber';
  document.querySelectorAll('.camera-grid canvas').forEach(canvas => {
    canvas.parentElement.hidden = !['front', 'arm'].some(kind => canvas.id === `camera-${selected}-${kind}`);
  });
  const state=member(), task = state?.task, running = active(task), online = performance.now()-lastFrame < 2000;
  const busy=pending.has(selected);
  $('phase').textContent = `${state?.machine_name?.split(' · ')[0] || 'Garden'} · ${running ? 'working' : 'standing by'}`;
  $('agent-status').textContent = running ? task.status.toUpperCase() : 'IDLE';
  $('run').disabled = busy || running || !online || !state?.runner.available;
  $('stop').disabled = !running || !online;
  $('stop-all').disabled = !latest?.active_tasks || !online;
  for (const id of ['goal','model']) $(id).disabled = busy || running;
  document.querySelectorAll('[data-goal]').forEach(button => button.disabled = busy || running);
  $('runner-note').textContent = state?.runner.available ? 'Independent rover task · host-managed heartbeat · idle uses no model calls' : state?.runner.message || 'Connecting…';
  $('fleet-status').textContent = (latest?.machines || []).map(machine=>`${machine.machine_name.split(' · ').slice(0,2).join(' · ')}: ${active(machine.task) ? 'working' : 'idle'}`).join('  /  ');
  $('home-status').textContent = `${state?.machine_name?.split(' · ')[0] || 'Rover'} home · shed dock · ${state?.home?.charging === 'mock-connected' ? 'mock-connected' : 'away'}`;
  $('harvest-status').textContent = `Selected rover basket · ${state?.box_count || 0} / 3 vegetables${state?.carried_bed ? ` · holding crop from bed ${state.carried_bed}` : ''}`;
  $('storage-status').textContent = `Shared shed storage · ${state?.stored_count || 0} / 3 delivered · ${(state?.storage_bins || []).map(bin => `${bin.crop}: ${bin.occupied ? 'stored' : 'empty'}`).join(' · ')}`;
  const key = selected+':'+(task ? `${task.task_id}:${task.revision}` : 'none');
  if (revision === key) return;
  revision = key;
  $('task-summary').textContent = task ? `${state.task_from_previous_world ? 'Previous run · ' : ''}${task.status.toUpperCase()}: ${task.summary || task.reason || task.goal}` : 'No task assigned to this rover. It will remain still.';
  $('timeline').replaceChildren(...(task?.events || []).slice(-20).map(event => {
    const li = document.createElement('li'), time = document.createElement('time'), message = document.createElement('span');
    time.textContent = new Date(event.time).toLocaleTimeString(); message.textContent = event.message;
    li.append(time,message); return li;
  }));
  $('timeline').scrollTop = $('timeline').scrollHeight;
  $('evidence').hidden = !task;
  if (task) $('evidence').href = `/api/tasks/${task.task_id}`;
}

window.addEventListener('garden-state', event => {
  latest = event.detail; lastFrame = performance.now();
  if ($('machine').options.length !== latest.machines.length) {
    $('machine').replaceChildren(...latest.machines.map(machine=>new Option(machine.machine_name,machine.machine_id)));
    if (!latest.machines.some(machine=>machine.machine_id===selected)) selected=latest.machines[0].machine_id;
    $('machine').value=selected;
    window.dispatchEvent(new CustomEvent('garden-select',{detail:selected}));
    if (active(member()?.task)) $('goal').value=member().task.goal;
  }
  const signature = JSON.stringify(latest.beds);
  if (signature !== bedRevision) {
    bedRevision = signature;
    $('beds').replaceChildren(...latest.beds.map(bed => {
      const item=document.createElement('p'); item.textContent=`Bed ${bed.bed} · ${bed.crop} · ${bed.pickable_remaining} pickable · ${bed.harvest_status}${bed.reserved_by ? ' · reserved' : ''}`; return item;
    }));
  }
  render();
});
setInterval(render, 500);

async function post(path, body) {
  const response = await fetch(path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(5000)});
  const result = await response.json();
  if (!response.ok) throw Error(result.reason || `HTTP ${response.status}`);
  return result;
}
$('run').onclick = async () => {
  const goal=$('goal').value.trim();
  if (!goal) { $('error').textContent='Enter a task first.'; return; }
  const id=selected; saveDraft(); pending.add(id); $('error').textContent=''; render();
  try { await post('/api/tasks',{machine_id:id,goal,model:$('model').value.trim() || null}); }
  catch(error){ $('error').textContent=error.message; }
  finally { pending.delete(id); render(); }
};
$('stop').onclick = async () => {
  try { await post(`/api/tasks/stop?machine_id=${encodeURIComponent(selected)}`,{}); }
  catch(error){ $('error').textContent=error.message; }
};
$('machine').onchange=()=>selectMachine($('machine').value);
$('camera-machine').onchange=()=>selectMachine($('camera-machine').value);
window.addEventListener('garden-pick', event => selectMachine(event.detail));
document.querySelectorAll('.hud, #world-hud').forEach(panel => {
  const key = `garden-hud-${panel.id}`;
  const saved = localStorage.getItem(key);
  if (saved !== null) panel.open = saved === 'true';
  panel.addEventListener('toggle', () => localStorage.setItem(key, String(panel.open)));
});
$('stop-all').onclick=async()=>{
  try { await post('/api/tasks/stop-all',{}); }
  catch(error){ $('error').textContent=error.message; }
};
document.querySelectorAll('[data-goal]').forEach(button => button.onclick=()=>{$('goal').value=button.dataset.goal;$('goal').focus();});
