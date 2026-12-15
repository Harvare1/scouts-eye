import { checkReport } from './report-rules.js';

const form = document.getElementById('report-form');
const panel = document.getElementById('report-check');
const progress = document.getElementById('check-progress');
const count = document.getElementById('check-count');
const status = document.getElementById('check-status');
const items = document.getElementById('check-items');
const jump = document.getElementById('check-return');
const controls = [...form.querySelectorAll('.field input, .field textarea')];
const chapters = [...form.querySelectorAll('.report-section')].map(section => ({
  id: section.querySelector('.tactics-editor').dataset.chapter,
  title: section.querySelector('summary').textContent,
  keys: section.dataset.fields.split(' '),
  section,
}));

function show(target) {
  for (let section = target.closest('details'); section; section = section.parentElement.closest('details')) {
    section.open = true;
  }
  target.focus({preventScroll: true});
  target.scrollIntoView({block: 'center'});
}

function group(title, rows) {
  if (!rows.length) return;
  const heading = document.createElement('h3');
  heading.textContent = title;
  items.append(heading);
  for (const [key, text] of rows) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.addEventListener('click', () => {
      if (key === 'board') {
        const section = form.querySelector('.report-section[open]') || chapters[0].section;
        show(section.querySelector('[data-action="players"]'));
      } else {
        const chapter = chapters.find(c => c.id === key);
        show(chapter ? chapter.section.querySelector('summary') : form.elements.namedItem(key));
      }
    });
    items.append(button);
  }
}

function update() {
  const fields = controls.map(control => ({
    key: control.name, value: control.value,
    label: control.closest('label').querySelector('span').textContent,
    evidence: control.closest('label').hasAttribute('data-evidence'),
    longText: control.tagName === 'TEXTAREA',
  }));
  const boards = JSON.parse(form.elements.namedItem('tactics').value || '{}');
  const result = checkReport({ fields, chapters, boards, exam: form.dataset.exam === 'yes' });
  const {filled, total, used, required, tips, empty} = result;
  progress.max = total;
  progress.value = filled;
  count.textContent = filled + ' av ' + total + ' fält · ' + Math.round(100 * filled / total) + ' %';
  const message = required.length ? 'Krav kvar inför inlämning (' + required.length + ')' : 'Minimikraven är uppfyllda';
  if (status.textContent !== message) status.textContent = message;
  panel.classList.toggle('needs-work', required.length > 0);
  jump.textContent = 'Rapportkontroll ↑ · ' + message;
  items.replaceChildren();
  group('Krav före inlämning', required);
  group('Tips inför granskning', tips);
  group('Tomma kapitel (' + empty.length + ')', empty.map(c => [c.id, c.title]));
  const note = document.createElement('p');
  note.className = 'small muted';
  note.textContent = 'Kapitel med taktiktavla: ' + used + ' av ' + chapters.length + '. Tavlor är frivilliga.';
  items.append(note);
  panel.hidden = jump.hidden = false;
}

let timer;
form.addEventListener('input', () => {
  clearTimeout(timer);
  timer = setTimeout(update, 180);
});
jump.addEventListener('click', () => show(panel.querySelector('summary')));
panel.addEventListener('toggle', () => {
  panel.querySelector('.check-toggle').textContent = panel.open ? 'Dölj detaljer' : 'Visa detaljer';
});
update();
