const $ = selector => document.querySelector(selector);
const {url, enabled, csrf} = $('#look').dataset;
const film = $('#film'), video = $('#screen'), message = $('#message'), run = $('#run');
const rows = [...document.querySelectorAll('.look-row')];
const selected = () => rows.filter(row => row.querySelector('.pick').checked);
let remaining = 0, busy = false, stop = false, endPreview = null, pending = false;
let known = new Set(), poll;
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const clock = n => Math.floor(n / 60) + ':' + String(Math.floor(n % 60)).padStart(2, '0');
const fail = error => {message.textContent = error.message || 'Försök igen.';};

function update() {
  const count = selected().length;
  $('#total').textContent = count + ' valda · högst ' + (count * .5).toFixed(2).replace('.', ',') + ' USD';
  $('#budget').textContent = remaining + ' försök kvar här. Högst 5 USD per rapport, 10 USD per klubb och 10 USD totalt i piloten. Även avbrutna försök reserverar 0,50 USD.';
  run.disabled = busy || pending || enabled !== 'yes' || !count || count > remaining ||
    !Number.isFinite(video.duration) || !$('#permission').checked || !$('#focus').value.trim();
  for (const row of rows) {
    const pick = row.querySelector('.pick');
    pick.disabled = busy || known.has(row.dataset.token) || pick.hasAttribute('data-long') ||
      (!pick.checked && count >= (enabled === 'yes' ? remaining : 10));
    row.querySelector('.center').disabled = busy;
    row.querySelector('.preview').disabled = busy;
  }
  for (const field of [film, $('#focus'), $('#permission')]) field.disabled = busy;
  $('#stop').hidden = !busy;
  video.controls = !busy;
}

function range(row) {
  const match = /^(\d{1,3}):([0-5]\d)$/.exec(row.querySelector('.center').value.trim());
  if (!match) throw Error('Skriv videotiden som minuter och sekunder, till exempel 23:40.');
  const center = Number(match[1]) * 60 + Number(match[2]);
  if (!Number.isFinite(video.duration)) throw Error('Välj en spelbar videofil först.');
  if (center >= video.duration || center > 18000) throw Error('Videotiden ligger utanför filmen. Justera tiden för sekvensen.');
  return {center, start: Math.max(0, center-15), end: Math.min(video.duration, center+15)};
}

film.onchange = () => {
  endPreview = null;
  if (video.src) URL.revokeObjectURL(video.src);
  video.removeAttribute('src');
  video.load();
  $('#permission').checked = false;
  if (film.files[0]) video.src = URL.createObjectURL(film.files[0]);
  update();
};
video.onloadedmetadata = () => {$('#clip').textContent = 'Filmens längd · ' + clock(video.duration); update();};
video.onerror = () => { if (film.files.length) fail(Error('Filmen kan inte spelas. Prova MP4 med H.264.')); };
video.ontimeupdate = () => {
  if (endPreview !== null && video.currentTime >= endPreview) {video.pause(); endPreview = null;}
};
for (const row of rows) {
  if (row.querySelector('.pick').disabled) row.querySelector('.pick').dataset.long = 'yes';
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
$('#look').addEventListener('input', update);

async function sample({start, end}) {
  video.pause();
  endPreview = null;
  const canvas = document.createElement('canvas');
  canvas.width = 768; canvas.height = 432;
  const ctx = canvas.getContext('2d');
  const scale = Math.min(768/video.videoWidth,432/video.videoHeight);
  const w = video.videoWidth*scale, h = video.videoHeight*scale;
  const frames = [];
  for (let t=start; t<end; t+=.5) {
    if (stop) throw Error('Stoppat innan bildserien skickades.');
    await new Promise((resolve,reject) => {
      const timer = setTimeout(() => {video.onseeked = null; reject(Error('Kunde inte läsa videorutan.'));},10000);
      video.onseeked = () => {clearTimeout(timer); video.onseeked = null; resolve();};
      video.currentTime = t;
    });
    ctx.drawImage(video,(768-w)/2,(432-h)/2,w,h);
    frames.push(canvas.toDataURL('image/jpeg',.78).split(',')[1]);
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
    if (!Number.isFinite(video.duration) || item.center >= video.duration) {
      film.scrollIntoView({block:'center'});
      $('#clip').textContent = 'Välj samma matchfilm som vid analysen.';
      return;
    }
    video.currentTime = Math.max(0, item.center-15);
    endPreview = item.center+15;
    video.scrollIntoView({block:'center'});
    await video.play().catch(fail);
  };
  card.append(replay);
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
      const frames=await sample(clip);
      if (stop) break;
      const job=await request('',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        body: JSON.stringify({permission:true,focus,token:clip.token,center:clip.center,frames})});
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
