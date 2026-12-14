'use strict';
const $ = id => document.getElementById(id);
function stored(key, fallback) { try { return sessionStorage.getItem(key) || fallback; } catch { return fallback; } }
function save(key, value) { try { sessionStorage.setItem(key, value); } catch { /* Private browser storage may be unavailable. */ } }
const token = location.hash.slice(1) || stored('mapper-token', '');
if (token) save('mapper-token', token);
history.replaceState(null, '', location.pathname);
let state, revision, selectedProfile, selectedButton = null, layer = 'main', category = 'mouse', tab = 'assign';
let plan = null, planContext = null, polling = false, stopped = false, connected = false, localBusy = false;
let operationSeen = '', historyStamp = '', eventStamp = '', connectionError = false;
const submittedContexts = new Map();
let drafts;
try { drafts = new Map(JSON.parse(stored('mapper-drafts', '[]'))); } catch { drafts = new Map(); }
const catalogMap = () => new Map((state?.catalog || []).map(r => [r.id, r]));
const profile = () => state?.profiles.find(p => p.id === selectedProfile);
const rows = () => profile()?.layers[layer] || [];
const rowFor = name => rows().find(r => r.name === name);
const contextKey = () => selectedProfile + ':' + layer;
function draft() {
  if (!drafts.has(contextKey()) || typeof drafts.get(contextKey()) !== 'object' || !drafts.get(contextKey())) drafts.set(contextKey(), {});
  return drafts.get(contextKey());
}
function persist() { save('mapper-drafts', JSON.stringify([...drafts])); }
function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function notify(text, error = false) {
  const close = element('button','×','notice-close');
  close.setAttribute('aria-label','通知を閉じる');
  close.addEventListener('click', () => { $('notice').hidden = true; });
  $('notice').replaceChildren(element('span',text),close);
  $('notice').classList.toggle('error', error);
  $('notice').hidden = !text;
}
async function api(path, data) {
  const options = {headers: {'X-Mapper-Token': token}, signal: AbortSignal.timeout(12000)};
  if (data !== undefined) {
    options.method = 'POST'; options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options), body = await response.json();
  if (!response.ok) throw new Error(body.error || '処理に失敗しました。');
  return body;
}
async function act(fn) {
  if (localBusy || stopped) return;
  localBusy = true; updateControls();
  try { await fn(); }
  catch (error) { notify(error.message, true); }
  finally { localBusy = false; if (!stopped) await refresh(); updateControls(); }
}
function showTab(value) {
  tab = value;
  document.querySelectorAll('.tab').forEach(n => { n.hidden = n.id !== 'tab-' + value; });
  document.querySelectorAll('[data-tab]').forEach(n => {
    n.classList.toggle('active', n.dataset.tab === value);
    n.setAttribute('aria-current', n.dataset.tab === value ? 'page' : 'false');
  });
  $('page-title').textContent = {assign:'EX-G PRO',current:'現在の割り当て',test:'入力を確認',history:'バックアップ'}[value];
  updateLeaders();
}
function invalidate() {
  plan = null; planContext = null;
  if ($('preview-dialog').open) $('preview-dialog').close();
  updateControls();
}
// Button coordinates are from ELECOM's installed M-XGx50MB device definition,
// relative to the center of its 650 × 550 setting image.
// The tilt points (-24.6,-21.6 / -16.5,-22.2) sit beside the wheel, right under the
// top-row callouts, so any leader to them would run behind another callout. Tilt
// callouts are placed in the top corners with an arrow mark and no leader.
const mouseLayout = [
  ['Button1',[-28.8,-25.6],8,27], ['Button6',[-33.7,-23.6],30,5],
  ['Button7',[-32.6,-17.8],51,5], ['Button5',[-32.3,-7.5],8,54],
  ['Button4',[-29.4,2],8,81], ['Button2',[-15.4,-28],76,27],
  ['Button3',[-20.3,-22.9],43,88], ['Button8',[25.7,-12],76,72],
  ['TiltLeft',null,8,5,'◀'], ['TiltRight',null,76,5,'▶']
];
const svgNS = 'http://www.w3.org/2000/svg';
function svgNode(tag, attrs) {
  const node = document.createElementNS(svgNS,tag);
  Object.entries(attrs).forEach(([k,v]) => node.setAttribute(k,v)); return node;
}
function buildMouse() {
  for (const [name,point,x,y,mark] of mouseLayout) {
    const button = element('button', undefined, 'mouse-callout');
    button.dataset.mouseButton = name; button.style.left = x + '%'; button.style.top = y + '%';
    button.setAttribute('aria-pressed','false');
    button.append(element('span',mark || name.slice(6),'number'),element('span','','mapping'));
    if (mark) button.classList.add('tilt');
    button.addEventListener('click', () => { selectedButton = name; paintSelection(); });
    button.addEventListener('dragover', e => {
      if (canEdit(name) && e.dataTransfer.types.includes('application/x-elecom-key')) {
        e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; button.classList.add('drag-over');
      }
    });
    button.addEventListener('dragleave', () => button.classList.remove('drag-over'));
    button.addEventListener('drop', e => {
      e.preventDefault(); button.classList.remove('drag-over');
      if (canEdit(name)) { selectedButton = name; assignKey(e.dataTransfer.getData('application/x-elecom-key')); }
    });
    $('mouse-buttons').append(button);
    if (!point) continue;
    const endX = 275 + (50 + point[0]) * 4.5, endY = -54 + (50 + point[1]) * 3.81;
    const line = svgNode('path', {'class':'mouse-leader','data-leader':name});
    line.dataset.x = endX; line.dataset.y = endY;
    $('mouse-leaders').append(line,svgNode('circle', {cx:endX,cy:endY,r:3,'class':'mouse-dot','data-dot':name}));
  }
  new ResizeObserver(updateLeaders).observe(document.querySelector('.mouse-stage'));
}
function updateLeaders() {
  const svg = $('mouse-diagram'), matrix = svg.getScreenCTM();
  if (!matrix || tab !== 'assign') return;
  for (const [name,,x] of mouseLayout) {
    const button = document.querySelector('[data-mouse-button="' + name + '"]');
    const line = document.querySelector('[data-leader="' + name + '"]');
    if (!button || !line) continue;
    const rect = button.getBoundingClientRect(), point = svg.createSVGPoint();
    point.x = x < 50 ? rect.right : rect.left; point.y = rect.y + rect.height / 2;
    const start = point.matrixTransform(matrix.inverse());
    line.setAttribute('d','M' + start.x + ',' + start.y + ' H' + ((start.x + Number(line.dataset.x))/2) + ' L' + line.dataset.x + ',' + line.dataset.y);
  }
}
function canEdit(name = selectedButton) {
  return Boolean(connected && !stopped && !localBusy && state?.compatible && !state?.test.running &&
    state?.operation?.status !== 'running' && rowFor(name)?.editable);
}
function assignKey(id) {
  const choice = catalogMap().get(id);
  if (!choice || choice.available === false || (choice.main_only && layer !== 'main') || !canEdit()) return;
  if (choice.number === rowFor(selectedButton).number) delete draft()[selectedButton];
  else draft()[selectedButton] = id;
  persist(); invalidate(); paintSelection();
}
function currentChanges() {
  const map = catalogMap();
  return Object.entries(draft()).filter(([name,id]) => rowFor(name)?.editable && map.has(id) && map.get(id).available !== false && (!map.get(id).main_only || layer === 'main') && map.get(id).number !== rowFor(name).number);
}
function paintSelection() {
  if (!state) return;
  const map = catalogMap(), pending = new Map(currentChanges());
  for (const [name] of mouseLayout) {
    const row = rowFor(name), button = document.querySelector('[data-mouse-button="' + name + '"]');
    if (!row) { button.hidden = true; continue; }
    button.hidden = false;
    const assigned = map.get(pending.get(name)), label = assigned?.label || row.label;
    const text = button.querySelector('.mapping'); text.replaceChildren(document.createTextNode(label),element('small',row.button_label));
    button.classList.toggle('selected', selectedButton === name);
    button.classList.toggle('pending', pending.has(name));
    button.classList.toggle('protected', !row.editable);
    button.setAttribute('aria-pressed', String(selectedButton === name));
    button.setAttribute('aria-label', name + ' ' + row.button_label + '：' + label + (pending.has(name) ? '（未保存）' : ''));
    button.title = row.button_label + ' · ' + row.label + (row.locked_reason ? ' · ' + row.locked_reason : row.editable ? '' : '（表示のみ）');
    document.querySelector('[data-leader="' + name + '"]')?.classList.toggle('selected',selectedButton === name);
    document.querySelector('[data-dot="' + name + '"]')?.classList.toggle('selected',selectedButton === name);
  }
  const row = rowFor(selectedButton), assignment = row && map.get(pending.get(row.name));
  $('selected-description').replaceChildren();
  if (row) {
    $('selected-description').append(element('strong',row.name + ' · ' + row.button_label),document.createTextNode('　' + row.label));
    if (assignment) $('selected-description').append(element('span',' → ' + assignment.label,'changed'));
  } else $('selected-description').textContent = 'ボタンを選択';
  $('selection-hint').textContent = !row ? (layer === 'main' ? 'Layer 0（通常機能）' : 'Layer 1（サブ機能）') + ' を編集中 · ボタンを選択してください。' : row.editable ? row.name + ' を選択中 · 下のキーで割り当てを変更' : row.locked_reason || row.name + ' は表示のみです。左・右クリックは維持します。';
  $('draft-count').textContent = pending.size ? pending.size + 'ボタンの変更・未保存' : '変更はありません';
  document.querySelector('.apply-bar').hidden = !pending.size;
  const others = [...drafts].filter(([key]) => key !== contextKey()).reduce((n,[,value]) => n + Object.keys(value || {}).length,0);
  $('apply-context').textContent = (profile()?.name || '') + ' / ' + (layer === 'main' ? '通常' : 'サブ機能') +
    (others ? ' · 他の機能にも下書きがあります' : ' · 保存前に変更内容を確認');
  document.querySelectorAll('[data-key]').forEach(node => {
    const choice = map.get(node.dataset.key);
    node.classList.toggle('assigned', Boolean(row && choice && choice.number === row.number));
    node.classList.toggle('pending', Boolean(assignment && choice?.id === assignment.id));
    node.setAttribute('aria-pressed',String(Boolean(assignment ? choice?.id === assignment.id : row && choice?.number === row.number)));
  });
  updateLeaders(); updateControls();
}
function renderPalette() {
  if (!state) return;
  const query = $('key-search').value.trim().toLocaleLowerCase();
  let choices = state.catalog.filter(r => query ? (r.label + ' ' + r.id).toLocaleLowerCase().includes(query) :
    category === 'mouse' ? ['mouse','keyboard','extended'].includes(r.category) :
    category === 'keyboard' ? ['keyboard','extended'].includes(r.category) : r.category === category);
  function rank(r) {
    if (r.category === 'mouse') return [257,258,259,262,261,265,266,263,264,260,516,517].indexOf(r.number);
    if (r.label === 'Esc') return -1;
    if (/^F\d+$/.test(r.label)) return 100 + Number(r.label.slice(1));
    return (r.number & 255) + ((r.number & 255) > 65 ? 200 : 0);
  }
  choices.sort((a,b) => rank(a)-rank(b));
  $('function-keys').replaceChildren(); $('keyboard-keys').replaceChildren();
  for (const choice of choices) {
    const shortLabels = {'左Ctrl':'L ctrl','右Ctrl':'R ctrl','左Shift':'L shift','右Shift':'R shift',
      '左Alt':'L alt','右Alt':'R alt','左Win':'L win','右Win':'R win','Left':'←','Right':'→','Up':'↑','Down':'↓'};
    const label = shortLabels[choice.label] || choice.label.replace(/^テンキー /,'');
    const node = element('button',label,'key-tile');
    node.dataset.key = choice.id; node.title = choice.unavailable_reason || ((choice.main_only && layer !== 'main') ? '通常機能（Layer 0）で設定してください。' : choice.description || choice.label) + (choice.requires_support && !state.support_ready ? ' · 適用には利用準備が必要です' : '');
    node.setAttribute('aria-label',choice.label + 'を割り当て');
    node.draggable = true;
    node.addEventListener('click', () => assignKey(choice.id));
    node.addEventListener('dragstart', e => {
      if (choice.available === false || (choice.main_only && layer !== 'main') || !connected || localBusy || state.operation?.status === 'running' || state.test.running) { e.preventDefault(); return; }
      e.dataTransfer.setData('application/x-elecom-key',choice.id); e.dataTransfer.effectAllowed = 'copy';
    });
    (['keyboard','extended'].includes(choice.category) ? $('keyboard-keys') : $('function-keys')).append(node);
  }
  $('no-keys').hidden = choices.length !== 0;
  document.querySelectorAll('[data-category]').forEach(node => {
    const active = node.dataset.category === category;
    node.setAttribute('aria-selected',String(active)); node.tabIndex = active ? 0 : -1;
  });
  paintSelection();
}
function renderRows() {
  const current = profile(); if (!current) return;
  $('current-rows').replaceChildren();
  const sub = new Map(current.layers.sub.map(r => [r.name,r]));
  for (const row of current.layers.main) {
    const tr = element('tr'), cell = element('td',row.button_label);
    cell.append(element('span',row.name,'button-code')); tr.append(cell);
    for (const value of [row,sub.get(row.name)]) {
      const col = element('td'), text = element('span',value?.label || '設定なし', /^F\d+$/.test(value?.label) ? 'key-chip' : value?.number === 517 ? 'disabled-label' : '');
      col.append(text); tr.append(col);
    }
    $('current-rows').append(tr);
  }
  $('read-status').textContent = current.layers.main.length + '項目を読み取り';
}
function changeText(change) {
  if (change.action === 'restore') return 'バックアップ ' + change.backup.split(/[\\/]/).pop() + ' の適用前へ復元';
  return change.connection + (change.layer ? ' · ' + (change.layer === 'main' ? 'Layer 0（通常）' : 'Layer 1（サブ）') : '') + ' · ' + change.button + '　' + change.before + ' → ' + change.after;
}
function renderHistory() {
  const stamp = JSON.stringify(state.history);
  if (stamp === historyStamp) return;
  historyStamp = stamp; $('history').replaceChildren();
  if (!state.history.length) { $('history').append(element('div','まだ割り当てを適用していません。適用時にここへ保存されます。','empty')); return; }
  for (const entry of state.history) {
    const item = element('div',undefined,'history-item'), info = element('div');
    info.append(element('strong',entry.id),element('p',({applied:'適用済み',rolled_back:'適用失敗・復元済み',prepared:'準備済み',rollback_failed:'復元の確認が必要'})[entry.status] || entry.status));
    entry.changes.forEach(c => info.append(element('p',changeText(c)))); item.append(info);
    if (entry.status === 'applied') {
      const button = element('button','復元する内容を確認','button secondary restore');
      button.addEventListener('click', () => act(async () => {
        plan = await api('/api/preview',{backup:entry.id}); planContext = null; renderPreview();
      }));
      item.append(button);
    }
    $('history').append(item);
  }
}
function renderPreview() {
  $('preview-title').textContent = plan.restoring ? '復元内容の確認' : '変更内容の確認';
  $('preview-context').textContent = plan.restoring ? '適用前の設定へ戻します。' : (profile()?.name || '') + ' / ' + (layer === 'main' ? '通常' : 'サブ機能');
  $('preview-changes').replaceChildren(...plan.changes.map(c => element('li',changeText(c))));
  $('preview-note').textContent = !plan.support_ready ? 'F13〜F24の利用準備が必要です。「利用準備・設定」で準備後、もう一度変更内容を確認してください。' :
    'Mouse Assistantを終了し、設定をバックアップしてから保存・再起動します。メーカー画面で編集中の変更は先に保存してください。';
  if (plan.changes.some(c => c.paired)) $('preview-note').textContent += '\nモード切替ボタンは両側で共有します。設定時はサブ側もモード切替にし、解除時はサブ側を無効に戻します。';
  $('apply').textContent = plan.restoring ? '再起動して復元' : '再起動して適用';
  $('preview-dialog').showModal(); updateControls();
}
function renderTest() {
  const test = state.test;
  $('test-status').textContent = test.running ? '● 記録中' : test.summary ? '確認終了' : '待機中';
  $('test-status').classList.toggle('ready',test.running);
  $('held').textContent = test.held.length ? test.held.join(' + ') : test.running ? '押されていません' : '—';
  const stamp = test.folder + ':' + test.events.at(-1)?.id + ':' + test.running;
  if (stamp !== eventStamp) {
    eventStamp = stamp;
    $('events').textContent = test.events.map(e => {
      const prefix = e.seconds.toFixed(3).padStart(7) + ' 秒  ';
      if (e.type === 'key' || e.type === 'mouse_button') return prefix + e.key + '  ' + ({down:'押下',up:'解放',repeat:'リピート'})[e.action];
      return prefix + 'ホイール' + (e.axis === 'horizontal' ? '横' : '縦') + ' ' + (e.delta > 0 ? '+' : '') + e.delta +
        '  保持: ' + (e.held.join(' + ') || 'なし') + ' / Windows状態: ' + (e.os_held.join(' + ') || 'なし');
    }).join('\n') || (test.running ? '入力を待っています…' : 'ここにキーの押下・解放とホイール入力を表示します。');
    $('events').scrollTop = $('events').scrollHeight;
  }
  const s = test.summary;
  $('test-summary').textContent = s ? s.error ? '記録エラー: ' + s.error :
    '記録 ' + s.elapsed_seconds.toFixed(1) + ' 秒 ／ ホイール ' + s.wheel + ' 件 ／ キー保持中のホイール ' + s.wheel_while_held + ' 件' +
    (s.held_at_stop.length ? ' ／ 解放未確認: ' + s.held_at_stop.join(', ') : '') : '';
}
function updateControls() {
  const busy = localBusy || state?.operation?.status === 'running', testing = state?.test.running;
  const available = Boolean(state && connected && !stopped && !busy && !testing && state.compatible);
  $('profile').disabled = !connected || stopped || busy || testing;
  document.querySelectorAll('[data-layer]').forEach(n => { n.disabled = !connected || stopped || busy || testing; });
  document.querySelectorAll('[data-mouse-button]').forEach(n => { n.disabled = !connected || stopped || busy || testing; });
  const choices=catalogMap();
  document.querySelectorAll('[data-key]').forEach(n => { n.disabled = !available || !rowFor(selectedButton)?.editable || choices.get(n.dataset.key)?.available === false || (choices.get(n.dataset.key)?.main_only && layer !== 'main'); });
  $('reset-draft').disabled = !available || !currentChanges().length;
  $('preview').disabled = !available || !currentChanges().length;
  $('reload').disabled = stopped || busy;
  $('install').disabled = !available || state.read_only || state.support_ready;
  $('remove').disabled = !available || state.read_only || !state.support_ready;
  $('apply').disabled = !available || state.read_only || !plan || !plan.support_ready;
  document.querySelectorAll('.restore').forEach(n => { n.disabled = !available || state.read_only; });
  $('test-start').disabled = !connected || stopped || busy || testing;
  $('test-stop').disabled = !connected || stopped || busy || !testing;
  $('download-events').disabled = !connected || stopped || !state?.test.folder;
  $('download-summary').disabled = !connected || stopped || !state?.test.summary;
  $('shutdown').disabled = stopped || busy || !connected;
  $('manufacturer-start').disabled = !connected || stopped || busy || testing || !state || state.read_only;
}
// Returns true when Mouse Assistant is stopped and nothing is about to start it.
function renderManufacturer() {
  const running = connected ? state?.manufacturer?.running : null, operation = state?.operation;
  const starting = running === false && operation?.status === 'running' && ['apply','start'].includes(operation.action);
  $('manufacturer-status').textContent = 'Mouse Assistant ' + (starting ? '起動中…' : running === true ? '動作中' : running === false ? '停止中' : '状態不明');
  $('manufacturer-dot').className = 'online-dot' + (running === true ? '' : running === false && !starting ? ' stopped' : ' unknown');
  $('manufacturer-start').hidden = running !== false || starting;
  return running === false && !starting;
}
async function refresh() {
  if (polling || stopped) return;
  polling = true;
  try {
    const next = await api('/api/state'), changed = revision !== next.revision;
    state = next; connected = true;
    if (connectionError) { connectionError = false; notify('接続が回復しました。'); }
    $('connection-status').textContent = 'このPCで動作中';
    if (changed) {
      if (revision && plan) { invalidate(); notify('保存設定が変わったため、変更内容をもう一度確認してください。'); }
      revision = next.revision;
      if (!state.profiles.some(p => p.id === selectedProfile)) selectedProfile = state.profiles.some(p => p.id === state.selected_profile) ? state.selected_profile : state.profiles[0]?.id;
      $('profile').replaceChildren(...state.profiles.map(p => new Option(p.name,p.id))); $('profile').value = selectedProfile;
      renderRows(); renderPalette();
    }
    $('connection').textContent = state.sync ? '無線受信機 ＋ Bluetooth · 同期' : '無線受信機の保存設定';
    $('support-description').textContent = state.support_ready ? 'F13〜F24の定義は準備済みです。' : '初回のみ必要です。メーカーのキー定義へ追加します。実行するとWindowsの管理者確認が表示されます。';
    $('install').textContent = state.support_ready ? '準備済み ✓' : '利用準備を実行';
    $('app-version').replaceChildren('EX-G Launcher · 1.3', element('br'), 'Mouse Assistant ' + (state.ma_version || '未確認の版'));
    const manufacturerStopped = renderManufacturer();
    const warnings = [manufacturerStopped && 'Mouse Assistantが起動していないため、割り当てたボタンは動作しません。' + (state.read_only ? '' : '上の「起動」で起動できます。'),
      state.compatibility_error,!state.enabled && 'Mouse Assistantの割り当て機能が無効です。メーカーアプリで有効にしてください。',
      state.extended_missing && 'F13〜F24を使う割り当てがありますが、追加定義がありません（Mouse Assistantの更新で元に戻った可能性があります）。「利用準備・設定」から利用準備を再実行してください。',
      state.read_only && '検証モード：実設定の変更は実行しません。'].filter(Boolean);
    $('compatibility').hidden = !warnings.length; $('compatibility').textContent = warnings.join('\n');
    const operation = state.operation, stamp = operation ? operation.id + ':' + operation.status : '';
    if (stamp && stamp !== operationSeen) {
      operationSeen = stamp;
      if (operation.status === 'running') notify({apply:'設定を保存し、Mouse Assistantを再起動しています…',start:'Mouse Assistantを起動しています…'}[operation.action] || 'Windowsの管理者確認後にキー定義を更新します…');
      else if (operation.status === 'error') notify(operation.message,true);
      else {
        notify(operation.result.message);
        if (operation.action === 'apply') {
          const appliedContext = submittedContexts.get(operation.id);
          if (appliedContext) drafts.delete(appliedContext);
          submittedContexts.delete(operation.id);
          persist(); invalidate(); paintSelection();
        }
      }
    }
    renderHistory(); renderTest(); updateControls();
  } catch (error) {
    connected = false; connectionError = true; invalidate(); renderManufacturer();
    $('connection-status').textContent = 'ローカルアプリに接続できません';
    notify('接続または設定の読み取りに失敗しました。再読込で確認できます。\n' + error.message,true); updateControls();
  } finally { polling = false; }
}
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const label = theme === 'dark' ? '明るい表示へ切り替え' : '暗い表示へ切り替え';
  $('theme').setAttribute('aria-label',label); $('theme').title = label; $('theme').textContent = theme === 'dark' ? '☼' : '☾';
  paintIcon($('theme'),theme === 'dark' ? 'sun' : 'moon');
  save('mapper-theme',theme);
}
setTheme(stored('mapper-theme','light') === 'dark' ? 'dark' : 'light');
$('theme').addEventListener('click', () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
document.querySelectorAll('[data-tab]').forEach(n => n.addEventListener('click', () => showTab(n.dataset.tab)));
document.querySelectorAll('[data-open-settings]').forEach(n => n.addEventListener('click', () => $('settings-dialog').showModal()));
document.querySelectorAll('[data-close-dialog]').forEach(n => n.addEventListener('click', () => n.closest('dialog').close()));
$('preview-dialog').addEventListener('close', () => { if (!localBusy) { plan = null; planContext = null; } updateControls(); });
document.querySelectorAll('[data-layer]').forEach(n => n.addEventListener('click', () => {
  layer = n.dataset.layer; invalidate();
  document.querySelectorAll('[data-layer]').forEach(b => b.setAttribute('aria-pressed',String(b.dataset.layer === layer)));
  renderRows(); renderPalette();
}));
$('profile').addEventListener('change', () => { selectedProfile = $('profile').value; selectedButton = null; invalidate(); renderRows(); renderPalette(); });
document.querySelectorAll('[data-category]').forEach(n => {
  function choose() { category = n.dataset.category; $('key-search').value = ''; renderPalette(); }
  n.addEventListener('click',choose);
  n.addEventListener('keydown',e => {
    const tabs = [...document.querySelectorAll('[data-category]')], i = tabs.indexOf(n);
    const index = e.key === 'ArrowRight' ? (i+1)%tabs.length : e.key === 'ArrowLeft' ? (i+tabs.length-1)%tabs.length : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length-1 : null;
    if (index !== null) { e.preventDefault(); tabs[index].click(); tabs[index].focus(); }
  });
});
$('key-search').addEventListener('input',renderPalette);
$('reset-draft').addEventListener('click', () => { drafts.delete(contextKey()); persist(); invalidate(); paintSelection(); });
$('reload').addEventListener('click', () => act(async () => { revision = null; invalidate(); }));
$('preview').addEventListener('click', () => act(async () => {
  plan = await api('/api/preview',{profile_id:selectedProfile,layer,assignments:Object.fromEntries(currentChanges())});
  planContext = contextKey(); renderPreview();
}));
$('apply').addEventListener('click', () => act(async () => {
  const result = await api('/api/apply',{plan_id:plan.id});
  submittedContexts.set(result.operation_id,planContext);
  $('preview-dialog').close();
}));
$('install').addEventListener('click', () => act(async () => { await api('/api/support',{action:'install'}); $('settings-dialog').close(); }));
$('remove').addEventListener('click', () => act(async () => { await api('/api/support',{action:'remove'}); $('settings-dialog').close(); }));
$('manufacturer-start').addEventListener('click', () => act(() => api('/api/manufacturer/start',{})));
$('test-start').addEventListener('click', () => act(() => api('/api/test/start',{})));
$('test-stop').addEventListener('click', () => act(() => api('/api/test/stop',{})));
async function download(name) {
  const response = await fetch('/api/log?file=' + name,{headers:{'X-Mapper-Token':token},signal:AbortSignal.timeout(12000)});
  if (!response.ok) throw new Error((await response.json()).error);
  const url = URL.createObjectURL(await response.blob()), link = element('a');
  link.href = url; link.download = name === 'events' ? 'elecom-key-events.jsonl' : 'elecom-key-summary.json';
  document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url),1000);
}
$('download-events').addEventListener('click', () => act(() => download('events')));
$('download-summary').addEventListener('click', () => act(() => download('summary')));
$('shutdown').addEventListener('click', () => act(async () => {
  await api('/api/shutdown',{}); stopped = true;
  notify('アプリを終了しました。このタブを閉じてください。'); $('connection-status').textContent = '終了しました'; updateControls();
}));
let keyScale = 1;
function zoom(delta) {
  keyScale = Math.max(.75,Math.min(1.5,Math.round((keyScale + delta)*100)/100));
  $('key-library').style.setProperty('--key-scale',keyScale);
  $('zoom-label').textContent = Math.round(keyScale*100) + '%';
  $('zoom-in').disabled = keyScale >= 1.5;
  $('zoom-out').disabled = keyScale <= .75;
}
$('zoom-in').addEventListener('click', () => zoom(.1));
$('zoom-out').addEventListener('click', () => zoom(-.1));
function paintIcon(node,name) {
  const paths = {
    mouse:['M8 3h8a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4V7a4 4 0 0 1 4-4z','M12 3v7'],
    keyboard:['M3 5h18v14H3z','M6 9h1m3 0h1m3 0h1m3 0h1M6 12h1m3 0h1m3 0h1m3 0h1M7 16h10'],
    test:['M2 12h4l3-7 5 14 3-7h5'],
    backup:['M5 7a8 8 0 1 1-1 9','M5 2v5H0','M12 7v5l3 2'],
    settings:['M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z','M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0'],
    help:['M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0','M9 8a3 3 0 1 1 5 3c-2 1-2 2-2 3','M12 17h.01'],
    power:['M12 2v9','M7 5a8 8 0 1 0 10 0'],
    reload:['M19 8a8 8 0 1 0 1 7','M19 3v5h-5'],
    moon:['M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11'],
    sun:['M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0','M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2'],
    plus:['M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0','M14 14l6 6M7 10h6m-3-3v6'],
    minus:['M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0','M14 14l6 6M7 10h6']
  };
  const svg=svgNode('svg',{viewBox:'0 0 24 24','aria-hidden':'true'});
  for(const d of paths[name])svg.append(svgNode('path',{d}));
  node.replaceChildren(svg);
}
for(const [selector,name] of [['[data-tab="assign"] span','mouse'],['[data-tab="current"] span','keyboard'],['[data-tab="test"] span','test'],['[data-tab="history"] span','backup'],['.sidebar [data-open-settings] span','settings'],['.secondary-nav a span','help'],['#shutdown span','power'],['#reload','reload'],['.toolbar [data-open-settings]','settings'],['#zoom-in','plus'],['#zoom-out','minus']])paintIcon(document.querySelector(selector),name);
buildMouse(); updateControls(); refresh(); setInterval(refresh,1000);
