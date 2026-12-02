// Focused tests for the business-level "Week Starts On" setting logic.
//
// Run with:  npm test   (node --test tests/)
//
// These cover the pure logic behind the Store Config week-start dropdown:
// the seven options, the Monday default, normalization/validation, loading the
// saved value, role permissions and inclusion in the save payload. The React
// control in Settings.jsx is a thin wrapper over these functions.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_WEEK_START,
  WEEK_START_DAYS,
  WEEK_START_OPTIONS,
  canEditStoreWeekStart,
  normalizeWeekStart,
  parseStoreWeekStart,
  weekStartLabel
} from '../src/utils/weekStarts.js';

import { buildStoreSettingsPayload } from '../src/utils/timezones.js';

// ─── The seven options ───────────────────────────────────────────────────

test('exposes all seven week-start days, Monday first', () => {
  assert.equal(DEFAULT_WEEK_START, 0);
  assert.deepEqual(WEEK_START_DAYS, [
    'Monday',
    'Tuesday',
    'Wednesday',
    'Thursday',
    'Friday',
    'Saturday',
    'Sunday'
  ]);
  assert.equal(WEEK_START_OPTIONS.length, 7);
  assert.deepEqual(
    WEEK_START_OPTIONS.map((option) => option.value),
    [0, 1, 2, 3, 4, 5, 6]
  );
  assert.equal(WEEK_START_OPTIONS[0].label, 'Monday');
  assert.equal(WEEK_START_OPTIONS[6].label, 'Sunday');
});

// ─── Normalization / validation ──────────────────────────────────────────

test('normalizes a valid integer day (0..6)', () => {
  for (let value = 0; value <= 6; value += 1) {
    assert.equal(normalizeWeekStart(value), value);
  }
});

test('accepts numeric strings from a <select>', () => {
  assert.equal(normalizeWeekStart('0'), 0);
  assert.equal(normalizeWeekStart('3'), 3);
  assert.equal(normalizeWeekStart('6'), 6);
});

test('rejects out-of-range, blank, boolean and non-numeric values', () => {
  assert.equal(normalizeWeekStart(-1), null);
  assert.equal(normalizeWeekStart(7), null);
  assert.equal(normalizeWeekStart(''), null);
  assert.equal(normalizeWeekStart('   '), null);
  assert.equal(normalizeWeekStart(null), null);
  assert.equal(normalizeWeekStart(undefined), null);
  assert.equal(normalizeWeekStart(true), null);
  assert.equal(normalizeWeekStart(false), null);
  assert.equal(normalizeWeekStart('Monday'), null);
  assert.equal(normalizeWeekStart(NaN), null);
});

// ─── Loading the saved value ─────────────────────────────────────────────

test('loads the saved week start from the store response', () => {
  assert.equal(parseStoreWeekStart({ weekStartsOn: 0 }), 0);
  assert.equal(parseStoreWeekStart({ weekStartsOn: 3 }), 3);
  assert.equal(parseStoreWeekStart({ weekStartsOn: 6 }), 6);
  assert.equal(parseStoreWeekStart({ weekStartsOn: '5' }), 5);
});

test('defaults to Monday when the backend field is missing or invalid', () => {
  assert.equal(parseStoreWeekStart({}), DEFAULT_WEEK_START);
  assert.equal(parseStoreWeekStart({ weekStartsOn: null }), DEFAULT_WEEK_START);
  assert.equal(parseStoreWeekStart({ weekStartsOn: undefined }), DEFAULT_WEEK_START);
  assert.equal(parseStoreWeekStart({ weekStartsOn: 99 }), DEFAULT_WEEK_START);
  assert.equal(parseStoreWeekStart(null), DEFAULT_WEEK_START);
  assert.equal(parseStoreWeekStart(undefined), DEFAULT_WEEK_START);
});

test('renders a readable label, defaulting to Monday', () => {
  assert.equal(weekStartLabel(0), 'Monday');
  assert.equal(weekStartLabel(6), 'Sunday');
  assert.equal(weekStartLabel(99), 'Monday');
  assert.equal(weekStartLabel(undefined), 'Monday');
});

// ─── Role permissions ────────────────────────────────────────────────────

test('only Admin may change the week start', () => {
  assert.equal(canEditStoreWeekStart('Admin'), true);
  assert.equal(canEditStoreWeekStart('Manager'), false);
  assert.equal(canEditStoreWeekStart('Staff'), false);
  assert.equal(canEditStoreWeekStart(undefined), false);
});

// ─── Saving via PUT /settings/store ──────────────────────────────────────

test('includes the selected week start when saving', () => {
  const payload = buildStoreSettingsPayload({
    name: 'Stockify Store',
    weekStartsOn: 6
  });

  assert.equal(payload.weekStartsOn, 6);
  assert.equal(payload.name, 'Stockify Store');
});

test('includes Monday (0) when it is selected', () => {
  assert.equal(buildStoreSettingsPayload({ weekStartsOn: 0 }).weekStartsOn, 0);
  assert.equal(buildStoreSettingsPayload({ weekStartsOn: '0' }).weekStartsOn, 0);
});

test('never sends or resets an invalid / missing week start', () => {
  assert.equal('weekStartsOn' in buildStoreSettingsPayload({ name: 'X' }), false);
  assert.equal('weekStartsOn' in buildStoreSettingsPayload({ weekStartsOn: '' }), false);
  assert.equal('weekStartsOn' in buildStoreSettingsPayload({ weekStartsOn: 9 }), false);
  assert.equal('weekStartsOn' in buildStoreSettingsPayload({ weekStartsOn: true }), false);
});

test('saving the week start preserves unrelated store fields', () => {
  const payload = buildStoreSettingsPayload({
    name: 'A',
    storeCode: 'B',
    gstNumber: 'C',
    phone: 'D',
    email: 'E',
    address: 'F',
    logoUrl: 'G',
    receiptHeader: 'H',
    receiptFooter: 'I',
    timezone: 'Asia/Kolkata',
    weekStartsOn: 4
  });

  assert.equal(payload.name, 'A');
  assert.equal(payload.storeCode, 'B');
  assert.equal(payload.gstNumber, 'C');
  assert.equal(payload.phone, 'D');
  assert.equal(payload.email, 'E');
  assert.equal(payload.address, 'F');
  assert.equal(payload.logoUrl, 'G');
  assert.equal(payload.receiptHeader, 'H');
  assert.equal(payload.receiptFooter, 'I');
  assert.equal(payload.timezone, 'Asia/Kolkata');
  assert.equal(payload.weekStartsOn, 4);
});
