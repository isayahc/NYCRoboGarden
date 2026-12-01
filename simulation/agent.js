const $ = id => document.getElementById(id);
let latest, lastFrame = 0, revision, bedRevision;
let activityFilter = 'all';
let selected = localStorage.getItem('garden-rover-selection') || 'garden-rover';
const pending = new Set(), drafts = new Map();
const active = task => task && ['starting','running'].includes(task.status);

const member = () => latest?.machines?.find(machine => machine.machine_id === selected) || latest;
function saveDraft() { drafts.set(selected, {goal:$('goal').value}); }
function selectMachine(id) {
  if (id === selected || !latest?.machines?.some(machine => machine.machine_id === id)) return;
  saveDraft(); selected=id; localStorage.setItem('garden-rover-selection',id);
  $('machine').value=id;
  const draft=drafts.get(id), state=member();
  $('goal').value=draft?.goal || (active(state?.task) ? state.task.goal : '');
  $('error').textContent='';
  window.dispatchEvent(new CustomEvent('garden-select',{detail:id}));
  render();
}

function render() {
  $('camera-machine').value = selected;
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
  $('goal').disabled = busy || running;
  document.querySelectorAll('[data-goal]').forEach(button => button.disabled = busy || running);
  $('runner-note').textContent = state?.runner.available ? '' : state?.runner.message || 'Connecting…';
  $('runner-note').hidden = Boolean(state?.runner.available);
  $('fleet-status').textContent = (latest?.machines || []).map(machine=>`${machine.machine_name.split(' · ').slice(0,2).join(' · ')}: ${active(machine.task) ? 'working' : 'idle'}`).join('  /  ');
  $('home-status').textContent = `${state?.machine_name?.split(' · ')[0] || 'Rover'} home · shed dock · ${state?.home?.charging === 'mock-connected' ? 'mock-connected' : 'away'}`;
  $('harvest-status').textContent = `Selected rover basket · ${state?.box_count || 0} / 3 vegetables${state?.carried_bed ? ` · holding crop from bed ${state.carried_bed}` : ''}`;
  $('storage-status').textContent = `Shared shed storage · ${state?.stored_count || 0} / 3 delivered · ${(state?.storage_bins || []).map(bin => `${bin.crop}: ${bin.occupied ? 'stored' : 'empty'}`).join(' · ')}`;
  const activityMachines = (latest?.machines || []).filter(machine => activityFilter === 'all' || machine.machine_id === activityFilter);
  const key = activityFilter+':'+activityMachines.map(machine => `${machine.machine_id}:${machine.task?.task_id}:${machine.task?.revision}`).join('|');
  if (revision === key) return;
  revision = key;
  const activityEvents = activityMachines.flatMap(machine => (machine.task?.events || []).map(event => ({
    ...event, robotName:machine.machine_id === 'garden-rover-2' ? 'Blue' : 'Amber',
  }))).sort((a,b) => new Date(a.time)-new Date(b.time)).slice(-20);
  $('timeline').replaceChildren(...activityEvents.map(event => {
    const li = document.createElement('li'), time = document.createElement('time'), message = document.createElement('span');
    time.textContent = new Date(event.time).toLocaleTimeString();
    message.textContent = `${event.robotName}: ${event.message}`;
    li.append(message,time); return li;
  }));
  $('timeline').scrollTop = $('timeline').scrollHeight;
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
  try { await post('/api/tasks',{machine_id:id,goal}); }
  catch(error){ $('error').textContent=error.message; }
  finally { pending.delete(id); render(); }
};
$('stop').onclick = async () => {
  try { await post(`/api/tasks/stop?machine_id=${encodeURIComponent(selected)}`,{}); }
  catch(error){ $('error').textContent=error.message; }
};
$('machine').onchange=()=>selectMachine($('machine').value);
$('camera-machine').onchange=()=>selectMachine($('camera-machine').value);
document.querySelectorAll('[data-activity-filter]').forEach(button => {
  button.onclick = () => {
    activityFilter = button.dataset.activityFilter;
    document.querySelectorAll('[data-activity-filter]').forEach(item => {
      item.setAttribute('aria-pressed', String(item.dataset.activityFilter === activityFilter));
    });
    render();
  };
});
window.addEventListener('garden-pick', event => selectMachine(event.detail));
document.querySelectorAll('.hud, #world-hud').forEach(panel => {
  const key = `garden-hud-${panel.id}`;
  const saved = localStorage.getItem(key);
  if (saved !== null) panel.open = saved === 'true';
  panel.addEventListener('toggle', () => localStorage.setItem(key, String(panel.open)));
});
const workspace = $('workspace');
const dockPanels = [$('camera-hud'), $('activity-hud')];
function updateDockLayout() {
  workspace.classList.toggle('agent-collapsed', !$('agent-hud').open);
  workspace.classList.toggle('dock-collapsed', dockPanels.every(panel => !panel.open));
}
[$('agent-hud'), ...dockPanels].forEach(panel => panel.addEventListener('toggle', updateDockLayout));
updateDockLayout();

for (const [id, property, initial, minimum, maximum, axis] of [
  ['sidebar-resizer', '--sidebar-width', 340, 280, 520, 'x'],
  ['bottom-resizer', '--dock-height', 270, 160, 480, 'y'],
]) {
  const handle = $(id), storageKey = `garden-layout-${id}`;
  const saved = Number(localStorage.getItem(storageKey));
  let size = saved > 0 && Number.isFinite(saved) ? saved : initial;
  let drag = null;
  function resize(value, persist = false) {
    const available = axis === 'x' ? workspace.clientWidth*.45 :
      (workspace.clientHeight-$('status-hud').offsetHeight-24)*.55;
    const max = Math.max(minimum, Math.min(maximum, available));
    size = Math.round(Math.max(minimum, Math.min(max, value)));
    workspace.style.setProperty(property, `${size}px`);
    handle.setAttribute('aria-valuemax', String(Math.round(max)));
    handle.setAttribute('aria-valuenow', String(size));
    if (persist) localStorage.setItem(storageKey, String(size));
  }
  resize(size);
  handle.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0) return;
    drag = {id:event.pointerId, start:axis === 'x' ? event.clientX : event.clientY, size};
    handle.setPointerCapture(event.pointerId);
    workspace.classList.add('resizing');
    event.preventDefault();
  });
  handle.addEventListener('pointermove', event => {
    if (!drag || drag.id !== event.pointerId) return;
    resize(drag.size + drag.start - (axis === 'x' ? event.clientX : event.clientY));
  });
  const stopResize = event => {
    if (!drag || drag.id !== event.pointerId) return;
    drag = null;
    workspace.classList.remove('resizing');
    resize(size, true);
    if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
  };
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) handle.addEventListener(event, stopResize);
  handle.addEventListener('keydown', event => {
    const grow = axis === 'x' ? 'ArrowLeft' : 'ArrowUp';
    const shrink = axis === 'x' ? 'ArrowRight' : 'ArrowDown';
    if (![grow, shrink, 'Home'].includes(event.key)) return;
    event.preventDefault();
    resize(event.key === 'Home' ? initial : size + (event.key === grow ? 20 : -20), true);
  });
  window.addEventListener('resize', () => resize(size));
}
$('stop-all').onclick=async()=>{
  try { await post('/api/tasks/stop-all',{}); }
  catch(error){ $('error').textContent=error.message; }
};
document.querySelectorAll('[data-goal]').forEach(button => button.onclick=()=>{$('goal').value=button.dataset.goal;$('goal').focus();});
