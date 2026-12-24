import assert from 'node:assert/strict';
import test from 'node:test';

import {
  isUsageLimitError, planLimitRows, planLimitsAge, tryAgainText, windowLabel, formatResetTime,
} from './agentPlanLimits.js';

const LIMITS = {
  plan: 'plus',
  as_of: 1000 - 7200,
  windows: [
    { minutes: 300, used_percent: 12.4, resets_at: 5000 },
    { minutes: 10080, used_percent: 100, resets_at: 9000 },
  ],
  credits: { balance: '0', unlimited: false, has_credits: false },
};
const formatTime = (epoch) => `t${epoch}`;

test('a usage-limit reply is told apart, with or without the agent words', () => {
  assert.equal(isUsageLimitError('The provider reported a usage or rate limit.'), true);
  assert.equal(isUsageLimitError('The provider reported a usage or rate limit. The agent said: x'), true);
  assert.equal(isUsageLimitError('The agent timed out.'), false);
  assert.equal(isUsageLimitError(undefined), false);
});

test('windows are named by their length', () => {
  assert.equal(windowLabel(300), '5-hour limit');
  assert.equal(windowLabel(10080), 'Weekly limit');
  assert.equal(windowLabel(1440), 'Daily limit');
  assert.equal(windowLabel(45), '45-minute limit');
});

test('rows say what is used and when it resets, then credits and plan; the age is apart', () => {
  assert.deepEqual(planLimitRows(LIMITS, { now: 1000, formatTime }), [
    { label: '5-hour limit', used: 12.4, detail: '12% used · resets t5000' },
    { label: 'Weekly limit', used: 100, detail: '100% used · resets t9000' },
    { label: 'Credits', detail: '0 left' },
    { label: 'Plan', detail: 'Plus' },
  ]);
  assert.deepEqual(
    planLimitRows({ windows: [{ minutes: 300, used_percent: 120, resets_at: 10 }],
      credits: { unlimited: true } }, { now: 1000, formatTime }),
    [{ label: '5-hour limit', used: 100, detail: '100% used · reset since then' },
      { label: 'Credits', detail: 'Unlimited' }],
  );
  assert.deepEqual(planLimitRows(null), []);
  assert.equal(planLimitsAge(LIMITS, { now: 1000 }), 'As of its last run, 2h ago.');
  assert.equal(planLimitsAge({}), '');
  assert.equal(typeof formatResetTime(0), 'string');
});

test('try again after the latest used-up window resets', () => {
  assert.equal(tryAgainText(LIMITS, { now: 1000, formatTime }), 'Try again after t9000.');
  const both = { windows: [...LIMITS.windows, { minutes: 300, used_percent: 100, resets_at: 4000 }] };
  assert.equal(tryAgainText(both, { now: 1000, formatTime }), 'Try again after t9000.');
  assert.equal(tryAgainText(LIMITS, { now: 9500, formatTime }), '');
  assert.equal(tryAgainText(null), '');
});
