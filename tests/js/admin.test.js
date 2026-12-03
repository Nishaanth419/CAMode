// Admin page helpers: the in-app confirmations. Run with: node --test tests/js/*.test.js
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const admin = require('../../frontend/js/admin.js');

test('admin confirmations name the action and the profile', () => {
  const copy = admin.adminConfirmCopy('deleteProfile', { name: 'Arjun' });
  assert.equal(copy.title, 'Delete Arjun?');
  assert.equal(copy.confirmLabel, 'Delete profile');
  assert.equal(copy.danger, true);
  assert.equal(copy.field, 'Type the profile name to confirm');
  assert.equal(admin.adminConfirmCopy('signOut', { name: 'Arjun' }).confirmLabel, 'Sign out everywhere');
  assert.throws(() => admin.adminConfirmCopy('nope', {}));
});

test('the sign-out confirmation keeps the data and has no field', () => {
  const copy = admin.adminConfirmCopy('signOut', { name: 'Arjun' });
  assert.equal(copy.title, 'Sign Arjun out everywhere?');
  assert.equal(copy.body, 'Every browser signed in to this profile is signed out. Their data stays.');
  assert.equal(copy.danger, false);
  assert.equal(copy.field, undefined);
});

test('only the confirm button confirms, and the typed name is sent as typed', () => {
  assert.equal(admin.confirmResult('cancel', 'Arjun'), null);
  assert.equal(admin.confirmResult('', 'Arjun'), null);
  assert.equal(admin.confirmResult('backdrop'), null);
  assert.deepEqual(admin.confirmResult('confirm', ' arjun '), { confirmed: true, typed: ' arjun ' });
  assert.deepEqual(admin.confirmResult('confirm'), { confirmed: true });
});

test('answer figures are formatted, and missing ones show a dash, never 0', () => {
  assert.equal(admin.percent(0.0525), '5.3%');
  assert.equal(admin.percent(null), '—');
  assert.equal(admin.seconds(12345), '12.3 s');
  assert.equal(admin.seconds(null), '—');
  assert.equal(admin.usd('0.004120'), '$0.0041');
  assert.equal(admin.usd('1.5'), '$1.50');
  assert.equal(admin.usd('0'), '$0.00');
  assert.equal(admin.usd(null), '—');
  assert.equal(
    admin.providerLine({ provider: 'openai', answers: 3, failed: 1, failedOver: 2, tokensPerAnswer: 25000, costPerAnswerUsd: '0.012000', priced: true }),
    '3 answered · 1 failed · 2 after a failover · 25,000 tokens · $0.0120 an answer',
  );
  assert.equal(
    admin.providerLine({ provider: 'openrouter', answers: 4, failed: 0, failedOver: 0, tokensPerAnswer: null, costPerAnswerUsd: null, priced: false }),
    '4 answered · tokens not reported · no price set',
  );
});
