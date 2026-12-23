import test from 'node:test';
import assert from 'node:assert/strict';
import { bucketCells, closeText, labelAligns, gex, level, regimeText } from '../../web/js/gamma-card.js';

test('gamma table cells show levels, signed $bn and a dash for a missing level', () => {
  assert.deepEqual(bucketCells({ name: '2-7DTE', flip: 7219.2, call_wall: 7350, put_wall: null, net_gex_bn: 6.237, call_oi: 1000, put_oi: 2500 }),
    ['2–7DTE', '7,219', '7,350', '—', '+6.24', '3,500']);
  assert.equal(gex(-5.361), '-5.36');
  assert.equal(level(undefined), '—');
});

test('regime text places the close against the flip, or says there is none', () => {
  assert.equal(regimeText(7301.33, { flip: 7278.9 }), 'close 7,301 is 0.31% above the flip 7,279');
  assert.equal(regimeText(7000, { flip: 7100 }), 'close 7,000 is 1.41% below the flip 7,100');
  assert.match(regimeText(7000, { flip: null }), /no negative-to-positive crossing/);
});

test('the prior close names its source, and an older record without one shows only the date', () => {
  assert.match(closeText({ spot: 7318.07, spot_source: 'Cboe daily close' }, '2026-12-22'), /^Prior close 7,318.* \(2026-12-22, Cboe daily close\)$/);
  assert.match(closeText({ spot: 7318.07 }, '2026-12-22'), / \(2026-12-22\)$/);
});

test('close and flip labels run apart when their lines are near, and stay centred otherwise', () => {
  assert.deepEqual(labelAligns(52, 48, 100), ['left', 'right']);
  assert.deepEqual(labelAligns(48, 52, 100), ['right', 'left']);
  assert.deepEqual(labelAligns(50, 50, 100), ['left', 'right']);
  assert.deepEqual(labelAligns(50, 0, 100), ['center', 'center']);
});
