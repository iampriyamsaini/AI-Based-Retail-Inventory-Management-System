// Utility formatters and helpers for Stockify AI

import { authStorage } from '../services/authStorage';

// The browser/device IANA timezone (e.g. "Asia/Kolkata") when available. Sent
// during register/login so the backend can store the user's real local
// timezone instead of inferring it from the phone number's country alone.
export const getDeviceTimezone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
  } catch {
    return '';
  }
};

// The timezone dates are rendered in: the signed-in user's stored timezone,
// falling back to the device timezone. The server's local timezone is never
// used as the user's timezone.
const resolveDisplayTimezone = (timeZone) =>
  timeZone ||
  authStorage.getProfile()?.timezone ||
  getDeviceTimezone() ||
  undefined;

// Backend timestamps are stored as naive UTC wall-clock values
// ("YYYY-MM-DD HH:MM"), so they must be parsed as UTC — parsing them as local
// time would display every instant shifted by the browser's UTC offset.
const parseTimestamp = (value) => {
  if (value instanceof Date) return value;

  const text = String(value).trim();
  const naiveUtc = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?$/.test(
    text
  );

  if (naiveUtc) {
    return new Date(`${text.replace(' ', 'T')}Z`);
  }

  return new Date(text);
};

// Exposed so callers that need the same zone as the formatters (e.g. hourly
// charts) resolve it identically: explicit zone, else the signed-in user's
// stored zone, else the device zone — never the server's.
export const getDisplayTimezone = (timeZone) => resolveDisplayTimezone(timeZone);

// Build a reader that returns the calendar day and hour of a timestamp *in
// the display timezone* rather than the browser's. Returns a reusable function
// so a chart can format many timestamps without rebuilding the Intl formatter
// each time.
export const makeZonedPartsReader = (timeZone) => {
  let formatter = null;

  try {
    formatter = new Intl.DateTimeFormat('en-GB', {
      timeZone: resolveDisplayTimezone(timeZone),
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false
    });
  } catch {
    formatter = null;
  }

  return (date) => {
    const moment = date instanceof Date ? date : new Date(date);

    if (isNaN(moment.getTime())) return null;

    if (!formatter) {
      return {
        year: moment.getFullYear(),
        month: moment.getMonth() + 1,
        day: moment.getDate(),
        hour: moment.getHours(),
        minute: moment.getMinutes()
      };
    }

    const parts = formatter.formatToParts(moment);
    const get = (type) => Number(parts.find((part) => part.type === type)?.value);

    return {
      year: get('year'),
      month: get('month'),
      day: get('day'),
      // Some engines render midnight as hour "24" when hour12 is false.
      hour: get('hour') % 24,
      minute: get('minute')
    };
  };
};

export const formatCurrency = (amount, currencySymbol = '₹') => {
  if (amount === undefined || amount === null || isNaN(amount)) return `${currencySymbol} 0.00`;
  const num = Number(amount);
  return `${currencySymbol} ${num.toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  })}`;
};

export const formatDate = (dateStr, timeZone) => {
  if (!dateStr) return '-';
  try {
    const text = String(dateStr).trim();

    // Calendar dates (no time component) are timezone-independent: the stored
    // "YYYY-MM-DD" is already the intended local day.
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      const [year, month, day] = text.split('-').map(Number);
      return new Date(year, month - 1, day).toLocaleDateString('en-IN', {
        year: 'numeric',
        month: 'short',
        day: 'numeric'
      });
    }

    const d = parseTimestamp(text);
    if (isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString('en-IN', {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      timeZone: resolveDisplayTimezone(timeZone)
    });
  } catch {
    return dateStr;
  }
};

// Date-only display in DD/MM/YYYY, used by receipts/invoices where a timestamp
// must not be shown. Reuses the same UTC-parsing and timezone resolution as
// formatDate/formatDateTime so the displayed day stays consistent across the app.
export const formatDateDDMMYYYY = (dateStr, timeZone) => {
  if (!dateStr) return '-';
  try {
    const text = String(dateStr).trim();

    // Calendar dates carry no time, so they are timezone-independent.
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
      const [year, month, day] = text.split('-');
      return `${day}/${month}/${year}`;
    }

    const d = parseTimestamp(text);
    if (isNaN(d.getTime())) return dateStr;

    const parts = new Intl.DateTimeFormat('en-GB', {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      timeZone: resolveDisplayTimezone(timeZone)
    }).formatToParts(d);

    const get = (type) => parts.find((part) => part.type === type)?.value || '';
    return `${get('day')}/${get('month')}/${get('year')}`;
  } catch {
    return dateStr;
  }
};

export const formatDateTime = (dateStr, timeZone) => {
  if (!dateStr) return '-';
  try {
    const d = parseTimestamp(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    return d.toLocaleString('en-IN', {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
      timeZone: resolveDisplayTimezone(timeZone)
    });
  } catch {
    return dateStr;
  }
};

// Calculate Days Remaining until expiry.
//
// Expiry is a calendar day, so it is read straight from the stored date and
// compared against "today" in the *display* timezone. Parsing a "YYYY-MM-DD"
// with `new Date()` would interpret it as UTC midnight and shift the day for
// browsers west of UTC; using the device clock would let the browser override
// the business's own day. Neither is acceptable here.
export const getExpiryStatus = (expiryDate, timeZone) => {
  const fallback = { label: 'Good', badgeClass: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400', days: 999 };

  if (!expiryDate) return fallback;

  const text = String(expiryDate).trim();

  let year;
  let month;
  let day;

  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);

  if (dateOnly) {
    year = Number(dateOnly[1]);
    month = Number(dateOnly[2]);
    day = Number(dateOnly[3]);
  } else {
    const parsed = parseTimestamp(text);

    if (isNaN(parsed.getTime())) return fallback;

    year = parsed.getUTCFullYear();
    month = parsed.getUTCMonth() + 1;
    day = parsed.getUTCDate();
  }

  const today = makeZonedPartsReader(timeZone)(new Date());

  if (!today) return fallback;

  const expUtc = Date.UTC(year, month - 1, day);
  const todayUtc = Date.UTC(today.year, today.month - 1, today.day);

  const diffDays = Math.round((expUtc - todayUtc) / (1000 * 60 * 60 * 24));

  if (diffDays < 0) {
    return {
      label: 'Expired',
      badgeClass: 'bg-rose-100 text-rose-700 dark:bg-rose-950/40 dark:text-rose-400 border border-rose-200 dark:border-rose-900',
      days: diffDays
    };
  } else if (diffDays <= 30) {
    return {
      label: `Near Expiry (${diffDays}d)`,
      badgeClass: 'bg-amber-100 text-amber-800 dark:bg-amber-950/40 dark:text-amber-400 border border-amber-200 dark:border-amber-900',
      days: diffDays
    };
  } else {
    return {
      label: `Good (${diffDays}d)`,
      badgeClass: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-400 border border-emerald-200 dark:border-emerald-900',
      days: diffDays
    };
  }
};

// Client-side CSV Exporter
export const exportToCSV = (filename, data) => {
  if (!data || !data.length) return;
  const headers = Object.keys(data[0]);
  const csvRows = [];
  
  // Header row
  csvRows.push(headers.join(','));

  // Data rows
  for (const row of data) {
    const values = headers.map(header => {
      const val = row[header];
      if (val === null || val === undefined) return '""';
      const escaped = ('' + val).replace(/"/g, '""');
      return `"${escaped}"`;
    });
    csvRows.push(values.join(','));
  }

  const csvString = csvRows.join('\r\n');
  const blob = new Blob([csvString], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.setAttribute('href', url);
  link.setAttribute('download', `${filename}_${new Date().toISOString().split('T')[0]}.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
};

// Client-side CSV Parser with row validation
export const parseCSV = (csvText, dataType = 'products') => {
  const lines = csvText.trim().split(/\r\n|\n/);
  if (lines.length < 2) {
    return { rows: [], errors: ['CSV file is empty or missing headers.'] };
  }

  // Parse headers
  const headerLine = lines[0];
  const headers = headerLine.split(',').map(h => h.trim().replace(/^["']|["']$/g, ''));

  const rows = [];
  const errors = [];

  for (let i = 1; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) continue;

    // Handle comma inside quotes simple parser
    const regex = /(?:,|\n|^)("(?:(?:"")*[^"]*)*"|[^",\n]*|(?:\n|$))/g;
    const values = [];
    let match;
    while ((match = regex.exec(line)) !== null && values.length < headers.length) {
      let val = match[1];
      if (val) {
        val = val.replace(/^["']|["']$/g, '').replace(/""/g, '"').trim();
      } else {
        val = '';
      }
      values.push(val);
      if (regex.lastIndex >= line.length) break;
    }

    const rowObj = {};
    headers.forEach((h, idx) => {
      rowObj[h] = values[idx] || '';
    });

    // Row-level validation (depends on the data type being imported)
    const rowNum = i + 1;

    if (dataType === 'products') {
      if (!rowObj.name && !rowObj.Name && !rowObj.productName && !rowObj['Product Name']) {
        errors.push(`Row ${rowNum}: Missing product name.`);
      }
    } else if (dataType === 'suppliers') {
      if (!rowObj.name && !rowObj.Name && !rowObj['Company Name']) {
        errors.push(`Row ${rowNum}: Missing supplier name.`);
      }
    } else if (dataType === 'inventory') {
      const hasProduct = rowObj.productId || rowObj['Product ID'] || rowObj.sku || rowObj.SKU || rowObj.productName || rowObj['Product Name'] || rowObj.name;
      if (!hasProduct) {
        errors.push(`Row ${rowNum}: Missing product reference (productId/SKU/name).`);
      }
      if (!rowObj.quantity && rowObj.quantity !== 0 && !rowObj['Quantity Change']) {
        errors.push(`Row ${rowNum}: Missing quantity.`);
      }
    }

    rows.push({
      ...rowObj,
      _rowNum: rowNum
    });
  }

  return { headers, rows, errors };
};
