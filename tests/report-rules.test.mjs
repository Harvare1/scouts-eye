import test from 'node:test';
import assert from 'node:assert/strict';
import { checkReport } from '../static/report-rules.js';

function check(values, options = {}) {
  const fields = Object.entries(values).map(([key, value]) => ({
    key, label: key, value, longText: key !== 'team',
    evidence: ['events', 'observations', 'high_press'].includes(key),
  }));
  return checkReport({ fields, chapters: [], boards: {}, exam: false, ...options });
}

test('whitespace is empty and only opposition accepts a conclusion instead', () => {
  const player = check({ events: ' ', recommendation: '\n', team: 'IF' });
  assert.deepEqual([player.filled, player.total], [1, 3]);
  assert.equal(player.required.length, 1);
  const opposition = check({ observations: '', recommendation: '', summary: 'Sök ytan.' });
  assert.deepEqual(opposition.required, []);
  assert.ok(opposition.tips.some(([key]) => key === 'recommendation'));
});

test('each observation needs a clock or a match minute, not a result or bad seconds', () => {
  const tips = events => check({events}).tips.filter(([key]) => key === 'events');
  assert.equal(tips('23:40 – pass\n90+2’ – skott\nminut 5 – inlägg\n35 min – press').length, 0);
  assert.equal(tips('23:40 – pass\n12:61 – skott').length, 1);
  assert.equal(tips('2:1, 4-3-3').length, 1);
  assert.equal(check({observations:'9:30 – skott', high_press:'Pressar'}).tips[0][0], 'high_press');
});

test('reused fields and real boards count as chapter content without double counting fields', () => {
  const chapters = ['a','b','c','d','e'].map((id, i) => ({id, keys: i < 2 ? ['summary'] : []}));
  const boards = { c: {markers:[{}]}, d: {arrows:[{}]}, e:{markers:[],arrows:[]} };
  const result = check({summary:'Flytta upp laget.'}, {chapters, boards});
  assert.equal(result.used, 2);
  assert.equal(result.total, 1);
  assert.deepEqual(result.empty.map(c => c.id), ['e']);
  assert.ok(!result.tips.some(([key]) => key === 'board'));
  assert.ok(check({summary:''}).tips.some(([key]) => key === 'board'));
});

test('repeated long texts warn once, short texts and metadata are ignored', () => {
  const text = 'Pressen startar vid bakåtpass.';
  const result = check({events:'23:40 – press', team:text, tactical:text, strengths:'PRESSEN  startar\nvid bakåtpass.',
    mental:'Stark', physical:'Stark', recommendation:'Följ upp.'});
  assert.deepEqual(result.tips.map(([key]) => key), ['strengths','board']);
});

test('Academy requires five distinct clocks, two points per list and sufficient text', () => {
  const exam = {events:'01:00\n01:00\n03:00\n04:00\n05:00', strengths:'1. Snabb\n2. ',
    weaknesses:'Press;Tajming', recommendation:'För kort', confidence:'För kort'};
  assert.deepEqual(check(exam, {exam:true}).required.map(([key]) => key),
    ['events','strengths','recommendation','confidence']);
  const valid = {observations:'1:00\n2:00\n3:00\n4:00\n5:00', strengths:'Snabb\nStark',
    weaknesses:exam.weaknesses, recommendation:'Vänd spelet med längre bollar.',
    limitations:'Bara en halvlek har observerats.'};
  assert.deepEqual(check(valid, {exam:true}).required, []);
});
