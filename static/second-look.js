import {matchTab, grabFrame, capture} from './match-tab.js';

const $ = selector => document.querySelector(selector);
const {url, enabled, csrf} = $('#look').dataset;
const link = $('#match-link'), video = $('#screen'), message = $('#message'), run = $('#run');
const rows = [...document.querySelectorAll('.look-row')];
const selected = () => rows.filter(row => row.querySelector('.pick').checked);
let remaining = 0, busy = false, stop = false, endPreview = null, pending = false;
let known = new Set(), poll;
let tabMode = false, capturing = false, prepared = null, requesting = false;
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const clock = n => Math.floor(n / 60) + ':' + String(Math.floor(n % 60)).padStart(2, '0');
const fail = error => {message.textContent = error.message || 'Försök igen.';};

function update() {
  const count = selected().length;
  const locked = busy || capturing || requesting;
  $('#total').textContent = count + ' valda · högst ' + (count * .5).toFixed(2).replace('.', ',') + ' USD';
  $('#budget').textContent = remaining + ' försök kvar här. Högst 5 USD per rapport, 10 USD per klubb och 10 USD totalt i piloten. Även avbrutna försök reserverar 0,50 USD.';
  run.disabled = locked || pending || enabled !== 'yes' || !count || count > remaining ||
    !link || (tabMode ? !prepared : !Number.isFinite(video.duration)) ||
    !$('#permission').checked || !$('#focus').value.trim();
  for (const row of rows) {
    const pick = row.querySelector('.pick');
    pick.disabled = !link || locked || known.has(row.dataset.token) || pick.hasAttribute('data-long') ||
      (!pick.checked && count >= Math.min(tabMode ? 1 : 10, enabled === 'yes' ? remaining : 10));
    row.querySelector('.center').disabled = locked || !link;
    row.querySelector('.preview').disabled = locked || !link;
    row.querySelector('.preview').hidden = tabMode || !link;
  }
  for (const field of [$('#focus'), $('#permission')]) field.disabled = locked || !link;
  $('#stop').hidden = !busy;
  if (!link) return;
  video.controls = !locked && !tabMode;
  if (!tabMode) return;
  const sharing = !!video.srcObject;
  $('#share').disabled = locked || sharing || !count || !$('#tab-consent').checked || !!prepared;
  $('#tab-consent').disabled = locked || sharing || !!prepared;
  $('#end-share').hidden = !sharing;
  $('#discard').disabled = locked;
  $('#record').hidden = !sharing || !count || locked;
  if (!capturing && !prepared) {
    try {
      if (!count) {$('#clip').textContent = 'Välj en situation.'; return;}
      const {start,end} = range(selected()[0]);
      $('#clip').textContent = 'Spela ' + clock(start) + ' – ' + clock(end) + ' i matchfliken.';
      $('#record').textContent = 'Starta bildurval vid ' + clock(start);
    } catch (e) {$('#clip').textContent = e.message; $('#record').disabled = true; return;}
    $('#record').disabled = false;
  }
}

function range(row) {
  const match = /^(\d{1,3}):([0-5]\d)$/.exec(row.querySelector('.center').value.trim());
  if (!match) throw Error('Skriv videotiden som minuter och sekunder, till exempel 23:40.');
  const center = Number(match[1]) * 60 + Number(match[2]);
  const duration = tabMode ? Infinity : video.duration;
  if (!tabMode && !Number.isFinite(duration)) throw Error('Vänta på matchfilmen eller öppna matchlänken.');
  if (center >= duration || center > 18000) throw Error('Videotiden ligger utanför filmen. Justera tiden för sekvensen.');
  return {center, start: Math.max(0, center-15), end: Math.min(duration, center+15)};
}

function disconnect() {
  video.srcObject?.getTracks().forEach(track => track.stop());
  video.srcObject = null;
  video.hidden = true;
  update();
}

function discard() {
  prepared = null;
  $('#review-frames').hidden = true;
  $('#frame').removeAttribute('src');
  $('#permission').checked = false;
  update();
}

function enableTab() {
  if (tabMode) return;
  tabMode = true;
  video.onerror = null;
  video.onloadedmetadata = null;
  video.removeAttribute('src');
  video.load();
  video.hidden = true;
  $('#direct-note').hidden = true;
  $('#tab-guide').hidden = false;
  selected().forEach(row => row.querySelector('.pick').checked=false);
  $('#share').onclick = async () => {
    requesting = true;
    update();
    try {
      const stream = await matchTab();
      stream.getVideoTracks()[0].onended = disconnect;
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
    } catch (e) {
      disconnect();
      fail(e.name === 'NotAllowedError' ? Error('Delning avbröts eller saknar tillstånd.') : e);
    } finally {requesting=false; update();}
  };
  $('#end-share').onclick = disconnect;
  $('#discard').onclick = discard;
  $('#scrub').oninput = () => {
    const index = Number($('#scrub').value);
    $('#frame').src = 'data:image/jpeg;base64,' + prepared.frames[index];
    $('#frame-time').textContent = 'Bild ' + (index+1) + ' av ' + prepared.frames.length + ' · cirka ' + clock(prepared.start + index/2);
  };
  $('#record').onclick = async () => {
    try {
      const row = selected()[0], clip = range(row);
      capturing = true;
      update();
      const frames = await capture(video, clip, n => {$('#clip').textContent = 'Håll sidan öppen · ' + n + ' sekunder kvar';});
      prepared = {...clip, frames, token:row.dataset.token};
      $('#scrub').max = frames.length-1;
      $('#scrub').value = Math.floor(frames.length/2);
      $('#scrub').oninput();
      $('#review-frames').hidden = false;
      $('#clip').textContent = 'Delningen är avslutad. Kontrollera att bilderna visar rätt situation och endast matchen.';
      $('#permission').checked = false;
    } catch(e) {fail(e);}
    finally {capturing = false; disconnect();}
  };
  window.addEventListener('pagehide', () => {disconnect(); discard();});
  update();
}

if (link && link.dataset.player === 'yes') enableTab();
else if (link) {
  video.hidden = false;
  $('#direct-note').hidden = false;
  video.crossOrigin = 'anonymous';
  video.onloadedmetadata = () => {
    if (!Number.isFinite(video.duration)) return enableTab();
    $('#clip').textContent = 'Filmens längd · ' + clock(video.duration);
    update();
  };
  video.onerror = enableTab;
  video.ontimeupdate = () => {
    if (endPreview !== null && video.currentTime >= endPreview) {video.pause(); endPreview = null;}
  };
  video.src = link.href;
}
for (const row of rows) {
  row.querySelector('.preview').onclick = async () => {
    try {
      const {start, end} = range(row);
      video.currentTime = start;
      endPreview = end;
      $('#clip').textContent = 'Videotid ' + clock(start) + ' – ' + clock(end);
      video.scrollIntoView({block:'center'});
      await video.play();
    } catch (e) {$('#clip').textContent = e.message; fail(e);}
  };
}
$('#look').addEventListener('input', event => {
  if (prepared && event.target.closest('.look-row')) discard();
  update();
});

async function sample({start, end}) {
  video.pause();
  endPreview = null;
  const frames = [];
  for (let t=start; t<end; t+=.5) {
    if (stop) throw Error('Stoppat innan bildserien skickades.');
    await new Promise((resolve,reject) => {
      const timer = setTimeout(() => {video.onseeked = null; reject(Error('Kunde inte läsa videorutan.'));},10000);
      video.onseeked = () => {clearTimeout(timer); video.onseeked = null; resolve();};
      video.currentTime = t;
    });
    frames.push(grabFrame(video));
  }
  return frames;
}

async function request(path, options) {
  const response = await fetch(url+path, {cache:'no-store', ...options});
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Kontrollera status innan du försöker igen.');
  return result;
}

function resultCard(item) {
  const card = document.createElement('article');
  card.className = 'card look-result';
  const add = (tag,text) => {const node=document.createElement(tag); node.textContent=text; card.append(node);};
  add('h3', item.clock + ' · ' + item.focus + ' · Videotid ' + clock(item.center));
  add('p', item.note);
  const replay = document.createElement('button');
  replay.className = 'btn outline small';
  replay.textContent = 'Se sekvensen igen';
  replay.onclick = async () => {
    if (busy) return;
    if (!link) return;
    if (tabMode) {
      link.scrollIntoView({block:'center'});
      $('#clip').textContent = 'Öppna matchlänken och spela från ' + clock(Math.max(0,item.center-15)) + '.';
      return;
    }
    if (!Number.isFinite(video.duration) || item.center >= video.duration) {
      link.scrollIntoView({block:'center'});
      $('#clip').textContent = 'Kontrollera att matchlänken fortfarande gäller.';
      return;
    }
    video.currentTime = Math.max(0, item.center-15);
    endPreview = item.center+15;
    video.scrollIntoView({block:'center'});
    await video.play().catch(fail);
  };
  if (link) card.append(replay);
  if (item.state !== 'ready') {add('p', item.reason || 'Astra analyserar sekvensen …'); return card;}
  add('strong','Oberoende bildanalys');
  add('p',item.observation);
  add('strong','Jämförelse med din kommentar');
  add('p',item.comparison);
  add('small','Beräknad API-kostnad ' + (item.micro_usd/1000000).toFixed(3) + ' USD');
  if (item.decision) {add('p', item.decision === 'accept' ? 'Bildanalysen har lagts till i utkastet.' : 'Avfärdad'); return card;}
  const actions = document.createElement('div');
  actions.className='buttons';
  for (const [choice,label] of [['accept','Lägg till bildanalysen i utkastet'],['reject','Avfärda']]) {
    const button=document.createElement('button');
    button.className=choice==='accept'?'btn':'btn outline';
    button.textContent=label;
    button.onclick=async () => {
      button.disabled=true;
      try {
        await request('/'+item.id+'/decision',{method:'POST',body:new URLSearchParams({choice,csrf})});
        await refresh();
      } catch(e) {fail(e); button.disabled=false;}
    };
    actions.append(button);
  }
  card.append(actions);
  return card;
}

async function refresh() {
  clearTimeout(poll);
  const {items,remaining:slots} = await request('/status');
  remaining = slots;
  pending = items.some(i => i.state === 'pending');
  known = new Set(items.filter(i => i.state !== 'failed').map(i => i.token));
  for (const row of rows) if (known.has(row.dataset.token)) row.querySelector('.pick').checked=false;
  $('#results').replaceChildren(...items.map(resultCard));
  update();
  if (pending && !busy) poll=setTimeout(() => refresh().catch(fail),3000);
  return items;
}
$('#stop').onclick = () => {stop=true; $('#stop').disabled=true;};
run.onclick = async () => {
  if (run.disabled) return;
  try {
    const list=selected().map(row => ({token:row.dataset.token,...range(row)}));
    const focus=$('#focus').value.trim();
    if (!/^[\p{L}\p{N}_ #.,-]{2,60}$/u.test(focus)) throw Error('Ange tröjfärg och eventuellt nummer, till exempel Gul 8.');
    if (!confirm('Skicka valda bildserier och kommentarer till OpenAI? Högst ' + (list.length*.5).toFixed(2) + ' USD.')) return;
    busy=true; stop=false; $('#stop').disabled=false; update();
    for (const [index,clip] of list.entries()) {
      if (stop) break;
      message.textContent='Läser bilder för sekvens ' + (index+1) + ' av ' + list.length + ' …';
      if (tabMode && (prepared?.token !== clip.token || prepared.center !== clip.center))
        throw Error('Förbered rätt sekvens först.');
      const frames=tabMode ? prepared.frames : await sample(clip);
      if (stop) break;
      const job=await request('',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        body: JSON.stringify({permission:true,focus,token:clip.token,center:clip.center,frames})});
      if (tabMode) discard();
      message.textContent='Granskar sekvens ' + (index+1) + ' av ' + list.length + ' … Håll sidan öppen.';
      let item;
      do {
        await pause(2500);
        item=(await refresh()).find(i => i.id===job.id);
      } while (item?.state==='pending');
      if (item?.state !== 'ready') throw Error(item?.reason || 'Kontrollera status.');
    }
    message.textContent=stop?'Kön stoppad.':'Klart. Granska svaren nedan innan du använder dem.';
  } catch(e) {fail(e);}
  finally {busy=false; update(); refresh().catch(fail);}
};
refresh().catch(fail);
