// Business week-start helpers for the Store Config "Week Starts On" control.
//
// The day a reporting week begins is a single business-level setting shared by
// every member of the business. It is stored as an integer on the business
// document (Monday == 0 ... Sunday == 6, matching Python's datetime.weekday()),
// so a value is never a locale/device preference and a missing value always
// means Monday. Everything here is pure so it can be unit tested directly.

// Monday == 0 ... Sunday == 6 (the stored representation).
export const DEFAULT_WEEK_START = 0;

export const WEEK_START_DAYS = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday'
];

// Ready-to-render <option> data for the dropdown (all seven days).
export const WEEK_START_OPTIONS = WEEK_START_DAYS.map((label, value) => ({
  value,
  label
}));

/**
 * Return `value` as an integer 0..6 (Monday==0) when it is a valid day,
 * otherwise null. Booleans, blanks and out-of-range values are rejected so a
 * stored value can never be coerced into the wrong day.
 */
export const normalizeWeekStart = (value) => {
  if (value === null || value === undefined || typeof value === 'boolean') {
    return null;
  }

  if (typeof value === 'string' && value.trim() === '') {
    return null;
  }

  const number = typeof value === 'number' ? value : Number(value);

  if (!Number.isInteger(number) || number < 0 || number > 6) {
    return null;
  }

  return number;
};

/**
 * The business week-start exactly as persisted by the API. A missing or
 * invalid value falls back to Monday — never to the device or server locale —
 * so every business always has a defined week with no data migration.
 */
export const parseStoreWeekStart = (store) => {
  if (!store || typeof store !== 'object') return DEFAULT_WEEK_START;

  const value = normalizeWeekStart(store.weekStartsOn);

  return value === null ? DEFAULT_WEEK_START : value;
};

/**
 * Readable label for a stored value, e.g. 0 -> "Monday". Invalid values read
 * as the Monday default rather than an undefined day.
 */
export const weekStartLabel = (value) => {
  const normalized = normalizeWeekStart(value);

  return WEEK_START_DAYS[
    normalized === null ? DEFAULT_WEEK_START : normalized
  ];
};

/**
 * Only an Admin may change the business week start; Managers and Staff inherit
 * it. The backend enforces the same rule on PUT /settings/store.
 */
export const canEditStoreWeekStart = (role) => role === 'Admin';
