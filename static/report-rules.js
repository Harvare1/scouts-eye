// The server decides whether a submission is accepted. These checks only guide the editor.
const clock = /(?<!\d)\d{1,3}:[0-5]\d(?!\d)/g;
const minute = /(?:\b(?:minut|min)\.?\s*\d{1,3}\b|\b\d{1,3}(?:\+\d{1,2})?\s*(?:['’′]|min(?:ut)?\b))/i;

function pointCount(value) {
  return value.split(/[\r\n;]+/).filter(line => /[^ \t•\d.)-]/.test(line)).length;
}

export function checkReport({ fields, chapters, boards, exam }) {
  const values = Object.fromEntries(fields.map(f => [f.key, f.value.trim()]));
  const required = [], tips = [];
  const player = 'events' in values;
  const events = player ? 'events' : 'observations';
  const uncertainty = player ? 'confidence' : 'limitations';
  const filled = fields.filter(f => values[f.key]).length;
  const used = chapters.filter(c => boards[c.id]?.markers?.length || boards[c.id]?.arrows?.length);

  if (exam) {
    const times = new Set(values[events].match(clock));
    if (times.size < 5) required.push([events, 'Ange fem olika tidsstämplar i formatet 23:40 (' + times.size + '/5).']);
    if (pointCount(values.strengths) < 2) required.push(['strengths', 'Skriv minst två styrkor på separata rader.']);
    if (pointCount(values.weaknesses) < 2) required.push(['weaknesses', 'Skriv minst två utvecklingsområden eller begränsningar på separata rader.']);
    if ([...values.recommendation].length < 20) required.push(['recommendation', 'Skriv en rekommendation på minst 20 tecken.']);
    if ([...values[uncertainty]].length < 20) required.push([uncertainty, 'Beskriv underlagets begränsningar med minst 20 tecken.']);
  } else if (!values.recommendation && !values.summary) {
    required.push(['recommendation', player ? 'Skriv en rekommendation.' : 'Skriv en rekommendation eller en slutsats.']);
  } else if (!values.recommendation) {
    tips.push(['recommendation', 'Komplettera slutsatsen med en rekommendation.']);
  }

  if (!exam && !values[events]) tips.push([events, 'Lägg till en konkret matchsituation med tidsstämpel.']);
  const seen = new Map();
  for (const {key, label, evidence, longText} of fields) {
    const value = values[key];
    if (!value) continue;
    if (evidence) {
      const needsClock = exam && key === events;
      const missing = value.split(/\r?\n/).some(line =>
        line.trim() && !line.match(clock) && (needsClock || !minute.test(line)));
      if (missing) tips.push([key, label + ' – ange tid på varje rad, exempelvis 23:40.']);
    }
    // Ignore short phrases, names, identical results and automatically reused PDF fields.
    const normalized = value.toLocaleLowerCase('sv').replace(/\s+/g, ' ');
    if (!longText || normalized.length < 20) continue;
    if (seen.has(normalized)) tips.push([key, label + ' – samma text som i ”' + seen.get(normalized) + '”.']);
    else seen.set(normalized, label);
  }

  const empty = chapters.filter(c => !used.includes(c) && !c.keys.some(key => values[key]));
  if (!used.length) tips.push(['board', 'Ingen taktiktavla används. Visa gärna ett mönster med spelare eller pilar.']);
  return { filled, total: fields.length, used: used.length, required, tips, empty };
}
