// Business timezone helpers for the Store Config selector.
//
// The complete IANA Time Zone Database is obtained at runtime from
// `Intl.supportedValuesOf('timeZone')`, which every current browser (and
// Node 18+) exposes. No timezone database dependency is bundled. Everything
// here is pure and runtime-agnostic so it can be unit tested directly.

import { normalizeWeekStart } from './weekStarts.js';

// tzdata "backward" links. Some engines (e.g. ICU builds) list the legacy
// identifier instead of the modern canonical one — Node reports
// "Asia/Calcutta" for what browsers call "Asia/Kolkata". Normalizing the list
// guarantees the identifier the backend stores (the modern name) is always
// present and searchable. This only renames zones; it never shortens the list.
const LEGACY_TO_CANONICAL = {
  GMT: 'UTC',
  'Etc/UTC': 'UTC',
  'Etc/GMT': 'UTC',
  Zulu: 'UTC',
  'Asia/Calcutta': 'Asia/Kolkata',
  'Asia/Katmandu': 'Asia/Kathmandu',
  'Asia/Rangoon': 'Asia/Yangon',
  'Asia/Saigon': 'Asia/Ho_Chi_Minh',
  'Asia/Dacca': 'Asia/Dhaka',
  'Asia/Macao': 'Asia/Macau',
  'Asia/Thimbu': 'Asia/Thimphu',
  'Asia/Ulan_Bator': 'Asia/Ulaanbaatar',
  'Asia/Chongqing': 'Asia/Shanghai',
  'Asia/Chungking': 'Asia/Shanghai',
  'Asia/Harbin': 'Asia/Shanghai',
  'Asia/Kashgar': 'Asia/Urumqi',
  'Africa/Asmera': 'Africa/Asmara',
  'Africa/Timbuktu': 'Africa/Bamako',
  'America/Buenos_Aires': 'America/Argentina/Buenos_Aires',
  'America/Catamarca': 'America/Argentina/Catamarca',
  'America/Cordoba': 'America/Argentina/Cordoba',
  'America/Mendoza': 'America/Argentina/Mendoza',
  'America/Indianapolis': 'America/Indiana/Indianapolis',
  'America/Fort_Wayne': 'America/Indiana/Indianapolis',
  'America/Louisville': 'America/Kentucky/Louisville',
  'America/Godthab': 'America/Nuuk',
  'Europe/Kiev': 'Europe/Kyiv',
  'Europe/Uzhgorod': 'Europe/Kyiv',
  'Europe/Zaporozhye': 'Europe/Kyiv',
  'Atlantic/Faeroe': 'Atlantic/Faroe',
  'Pacific/Ponape': 'Pacific/Pohnpei',
  'Pacific/Truk': 'Pacific/Chuuk',
  'Australia/Canberra': 'Australia/Sydney',
  'Australia/NSW': 'Australia/Sydney',
  'Australia/Victoria': 'Australia/Melbourne',
  'Australia/Queensland': 'Australia/Brisbane',
  'Australia/Tasmania': 'Australia/Hobart',
  'Australia/South': 'Australia/Adelaide',
  'Australia/North': 'Australia/Darwin',
  'Australia/West': 'Australia/Perth',
  'Brazil/East': 'America/Sao_Paulo',
  'Brazil/West': 'America/Manaus',
  'Mexico/General': 'America/Mexico_City',
  'US/Eastern': 'America/New_York',
  'US/Central': 'America/Chicago',
  'US/Mountain': 'America/Denver',
  'US/Pacific': 'America/Los_Angeles'
};

// Resilience only: used when the runtime has no `Intl.supportedValuesOf`
// (not the case for any current browser or Node 18+). The runtime API is the
// primary source of the complete list; this is never the main list.
const FALLBACK_TIMEZONES = [
  'UTC',
  'Africa/Cairo', 'Africa/Johannesburg', 'Africa/Lagos', 'Africa/Nairobi',
  'America/Argentina/Buenos_Aires', 'America/Chicago', 'America/Denver',
  'America/Los_Angeles', 'America/Mexico_City', 'America/New_York',
  'America/Sao_Paulo', 'America/Toronto',
  'Asia/Bangkok', 'Asia/Dhaka', 'Asia/Dubai', 'Asia/Hong_Kong',
  'Asia/Jakarta', 'Asia/Karachi', 'Asia/Kathmandu', 'Asia/Kolkata',
  'Asia/Kuala_Lumpur', 'Asia/Manila', 'Asia/Riyadh', 'Asia/Seoul',
  'Asia/Shanghai', 'Asia/Singapore', 'Asia/Tokyo',
  'Australia/Perth', 'Australia/Sydney',
  'Europe/Amsterdam', 'Europe/Berlin', 'Europe/London', 'Europe/Madrid',
  'Europe/Moscow', 'Europe/Paris', 'Europe/Rome',
  'Pacific/Auckland'
];

const normalizeZoneId = (zone) => LEGACY_TO_CANONICAL[zone] || zone;

// Offset labels are cached per zone per UTC day: computing an offset builds an
// Intl formatter, and a 400-item list would rebuild them on every render.
const offsetCache = new Map();

/**
 * The complete, de-duplicated, alphabetically sorted list of IANA timezone
 * identifiers available to the runtime. Always includes "UTC".
 */
export const getIanaTimezones = () => {
  let ids = [];

  try {
    if (typeof Intl !== 'undefined' && typeof Intl.supportedValuesOf === 'function') {
      ids = Intl.supportedValuesOf('timeZone') || [];
    }
  } catch {
    ids = [];
  }

  if (!ids.length) {
    ids = FALLBACK_TIMEZONES.slice();
  }

  const unique = new Set();

  for (const id of ids) {
    if (id) unique.add(normalizeZoneId(id));
  }

  // "UTC" is a valid, backend-supported zone but is omitted by some engines.
  unique.add('UTC');

  return Array.from(unique).sort();
};

/**
 * True when `zone` is a name the runtime can resolve (modern or legacy IANA).
 */
export const isValidIanaTimezone = (zone) => {
  if (typeof zone !== 'string' || !zone.trim()) return false;

  try {
    // Throws a RangeError for an unknown zone.
    new Intl.DateTimeFormat('en-US', { timeZone: zone.trim() });
    return true;
  } catch {
    return false;
  }
};

/**
 * The option list with `zone` guaranteed to be selectable. The saved business
 * zone is injected even if the engine names it differently, and the original
 * array reference is returned when the zone is already present (so it is safe
 * to call on every render).
 */
export const ensureTimezoneOption = (options, zone) => {
  const list = Array.isArray(options) ? options : [];

  if (typeof zone !== 'string') return list;

  const trimmed = zone.trim();

  if (!trimmed || !isValidIanaTimezone(trimmed) || list.includes(trimmed)) {
    return list;
  }

  return [...list, trimmed].sort();
};

/**
 * Filter the list by a free-text query. Matches the IANA identifier, its city
 * and its region/continent — e.g. "Asia/Kolkata", "Kolkata" and "asia" all
 * match "Asia/Kolkata". Underscores are treated as spaces so "new york"
 * matches "America/New_York". Multiple terms must all match.
 */
export const searchTimezones = (query, options) => {
  const list = Array.isArray(options) ? options : getIanaTimezones();
  const raw = (query || '').trim().toLowerCase();

  if (!raw) return list;

  const terms = raw.split(/\s+/).filter(Boolean);

  return list.filter((id) => {
    const compact = id.toLowerCase();
    const spaced = compact.replace(/[_/]+/g, ' ');

    return terms.every(
      (term) => spaced.includes(term) || compact.includes(term)
    );
  });
};

/**
 * The current UTC offset for `zone`, DST-aware (e.g. "GMT+05:30"). Computed
 * from the live IANA rules via Intl, so a daylight-saving change is reflected
 * automatically for the supplied instant.
 */
export const timezoneOffsetLabel = (zone, date = new Date()) => {
  const stamp = `${zone}|${date.getUTCFullYear()}-${date.getUTCMonth()}-${date.getUTCDate()}`;

  if (offsetCache.has(stamp)) return offsetCache.get(stamp);

  let label = '';

  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone: zone,
      timeZoneName: 'longOffset'
    }).formatToParts(date);

    label = parts.find((part) => part.type === 'timeZoneName')?.value || '';
  } catch {
    label = '';
  }

  offsetCache.set(stamp, label);
  return label;
};

/**
 * Readable option label, e.g. "Asia/Kolkata (GMT+05:30)".
 */
export const formatTimezoneLabel = (zone, date = new Date()) => {
  const offset = timezoneOffsetLabel(zone, date);

  return offset ? `${zone} (${offset})` : zone;
};

/**
 * The business timezone exactly as persisted by the API. Never falls back to
 * the browser/device timezone (that would silently override the business's
 * authoritative zone). Returns "" when nothing is stored.
 */
export const parseStoreTimezone = (store) => {
  if (!store || typeof store !== 'object') return '';

  return typeof store.timezone === 'string' ? store.timezone.trim() : '';
};

/**
 * Build the PUT /settings/store payload from the Store Config form. Every
 * existing field is preserved. The timezone is included only when the Admin
 * currently holds a valid IANA name, so saving unrelated settings can never
 * clear, reset or overwrite the stored business timezone.
 */
export const buildStoreSettingsPayload = (form = {}) => {
  const payload = {
    name: form.name ?? '',
    storeCode: form.storeCode ?? '',
    gstNumber: form.gstNumber ?? '',
    phone: form.phone ?? '',
    email: form.email ?? '',
    address: form.address ?? '',
    logoUrl: form.logoUrl ?? '',
    receiptHeader: form.receiptHeader ?? '',
    receiptFooter: form.receiptFooter ?? ''
  };

  // Only send a GST rate when one is actually configured (unchanged behavior).
  const rate = Number(form.taxRate);

  if (form.taxRate !== '' && Number.isFinite(rate)) {
    payload.taxRate = rate;
  }

  const timezone = typeof form.timezone === 'string' ? form.timezone.trim() : '';

  if (timezone && isValidIanaTimezone(timezone)) {
    payload.timezone = timezone;
  }

  // The business week start is stored as an integer 0..6 (Monday==0). It is
  // included only when the form holds a valid day, so saving unrelated
  // settings can never reset or clear the configured week.
  const weekStart = normalizeWeekStart(form.weekStartsOn);

  if (weekStart !== null) {
    payload.weekStartsOn = weekStart;
  }

  return payload;
};

/**
 * Only an Admin may change the business timezone; other roles follow the
 * existing Store Config permissions (the backend enforces this as well).
 */
export const canEditStoreTimezone = (role) => role === 'Admin';

/**
 * A displayable message from a failed Store Settings request.
 */
export const resolveStoreSaveError = (error, fallback = 'Failed to update store configuration') => {
  const detail = error?.response?.data?.detail;

  if (typeof detail === 'string' && detail.trim()) return detail.trim();

  if (typeof error?.message === 'string' && error.message.trim()) {
    return error.message.trim();
  }

  return fallback;
};
