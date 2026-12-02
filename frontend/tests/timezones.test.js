// Focused tests for the Business Timezone selector logic.
//
// Run with:  npm test   (node --test tests/)
//
// These cover the pure logic behind the Store Config timezone selector:
// loading, searching, selection labelling, saving, role permissions and API
// error handling. The React component (TimezoneSelect) is a thin wrapper over
// these functions.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  buildStoreSettingsPayload,
  canEditStoreTimezone,
  ensureTimezoneOption,
  formatTimezoneLabel,
  getIanaTimezones,
  isValidIanaTimezone,
  parseStoreTimezone,
  resolveStoreSaveError,
  searchTimezones,
  timezoneOffsetLabel
} from '../src/utils/timezones.js';

// ─── Complete IANA list ──────────────────────────────────────────────────

test('loads the complete IANA list from the runtime', () => {
  const list = getIanaTimezones();

  assert.ok(Array.isArray(list));
  assert.ok(list.length > 300, `expected > 300 zones, got ${list.length}`);
  assert.ok(list.includes('Asia/Kolkata'), 'Asia/Kolkata must be present');
  assert.ok(list.includes('Europe/London'));
  assert.ok(list.includes('America/New_York'));
  assert.ok(list.includes('UTC'), 'UTC must be included');
});

test('the list is de-duplicated and sorted', () => {
  const list = getIanaTimezones();
  const sorted = [...list].sort();

  assert.deepEqual(list, sorted);
  assert.equal(new Set(list).size, list.length);
});

// ─── Searching ───────────────────────────────────────────────────────────

test('searches by IANA identifier', () => {
  const list = getIanaTimezones();

  assert.ok(searchTimezones('Asia/Kolkata', list).includes('Asia/Kolkata'));
});

test('searches by city', () => {
  const list = getIanaTimezones();

  assert.ok(searchTimezones('Kolkata', list).includes('Asia/Kolkata'));
  assert.ok(searchTimezones('London', list).includes('Europe/London'));
});

test('search is case-insensitive and handles multi-word cities', () => {
  const list = getIanaTimezones();

  assert.ok(searchTimezones('kolkata', list).includes('Asia/Kolkata'));
  assert.ok(searchTimezones('new york', list).includes('America/New_York'));
});

test('searches by region/continent', () => {
  const list = getIanaTimezones();
  const asia = searchTimezones('asia', list);

  assert.ok(asia.length > 10);
  assert.ok(asia.every((zone) => zone.toLowerCase().includes('asia')));
});

test('an empty query returns the whole list', () => {
  const list = getIanaTimezones();

  assert.equal(searchTimezones('', list).length, list.length);
});

test('an unmatched query returns nothing', () => {
  const list = getIanaTimezones();

  assert.deepEqual(searchTimezones('Not/AZone', list), []);
});

// ─── Selection labelling / current offsets ───────────────────────────────

test('displays a readable label with the current UTC offset', () => {
  assert.equal(formatTimezoneLabel('Asia/Kolkata'), 'Asia/Kolkata (GMT+05:30)');
  assert.equal(timezoneOffsetLabel('UTC'), 'GMT+00:00');
});

test('offsets reflect daylight-saving changes', () => {
  const winter = timezoneOffsetLabel('America/New_York', new Date('2026-01-15T12:00:00Z'));
  const summer = timezoneOffsetLabel('America/New_York', new Date('2026-07-15T12:00:00Z'));

  assert.equal(winter, 'GMT-05:00');
  assert.equal(summer, 'GMT-04:00');
  assert.notEqual(winter, summer);
});

test('the saved zone is always selectable even under a legacy alias', () => {
  const list = ensureTimezoneOption(['UTC', 'Europe/London'], 'Asia/Kolkata');

  assert.ok(list.includes('Asia/Kolkata'));
  assert.ok(list.includes('Europe/London'));
  // Already-present zones preserve the original array reference.
  assert.equal(ensureTimezoneOption(list, 'Asia/Kolkata'), list);
});

// ─── Loading from GET /settings/store ────────────────────────────────────

test('loads the saved business timezone from the store response', () => {
  assert.equal(parseStoreTimezone({ timezone: 'Asia/Kolkata' }), 'Asia/Kolkata');
  assert.equal(parseStoreTimezone({ timezone: '  Europe/London  ' }), 'Europe/London');
});

test('never substitutes a device timezone when the business has none', () => {
  assert.equal(parseStoreTimezone({}), '');
  assert.equal(parseStoreTimezone({ timezone: '' }), '');
  assert.equal(parseStoreTimezone({ timezone: null }), '');
  assert.equal(parseStoreTimezone(null), '');
  assert.equal(parseStoreTimezone(undefined), '');
});

// ─── Saving via PUT /settings/store ──────────────────────────────────────

test('includes the selected timezone when saving', () => {
  const payload = buildStoreSettingsPayload({
    name: 'Stockify Store',
    storeCode: 'STK-01',
    timezone: 'Asia/Kolkata',
    taxRate: 5
  });

  assert.equal(payload.timezone, 'Asia/Kolkata');
  assert.equal(payload.name, 'Stockify Store');
  assert.equal(payload.storeCode, 'STK-01');
  assert.equal(payload.taxRate, 5);
});

test('preserves every existing Store Config field', () => {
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
    timezone: 'Asia/Kolkata'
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
});

test('never sends or resets the timezone when it is unset', () => {
  assert.equal('timezone' in buildStoreSettingsPayload({ name: 'X', timezone: '' }), false);
  assert.equal('timezone' in buildStoreSettingsPayload({ name: 'X' }), false);
});

test('never sends an invalid timezone', () => {
  assert.equal('timezone' in buildStoreSettingsPayload({ timezone: 'Mars/Olympus' }), false);
});

// ─── Validation ──────────────────────────────────────────────────────────

test('validates IANA timezone names', () => {
  assert.equal(isValidIanaTimezone('Asia/Kolkata'), true);
  assert.equal(isValidIanaTimezone('UTC'), true);
  assert.equal(isValidIanaTimezone('Mars/Olympus'), false);
  assert.equal(isValidIanaTimezone(''), false);
  assert.equal(isValidIanaTimezone(undefined), false);
});

// ─── Role permissions ────────────────────────────────────────────────────

test('only Admin may edit the business timezone', () => {
  assert.equal(canEditStoreTimezone('Admin'), true);
  assert.equal(canEditStoreTimezone('Manager'), false);
  assert.equal(canEditStoreTimezone('Staff'), false);
  assert.equal(canEditStoreTimezone(undefined), false);
});

// ─── API error handling ──────────────────────────────────────────────────

test('surfaces the backend detail message on failure', () => {
  const error = {
    response: {
      data: { detail: 'Please provide a valid IANA timezone (e.g. Asia/Kolkata)' }
    }
  };

  assert.equal(
    resolveStoreSaveError(error),
    'Please provide a valid IANA timezone (e.g. Asia/Kolkata)'
  );
});

test('falls back to the error message then the default', () => {
  assert.equal(resolveStoreSaveError({ message: 'Network Error' }), 'Network Error');
  assert.equal(resolveStoreSaveError(null), 'Failed to update store configuration');
  assert.equal(resolveStoreSaveError({}, 'custom'), 'custom');
});
