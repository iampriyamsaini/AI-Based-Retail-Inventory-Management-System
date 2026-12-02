/**
 * Central error-message helper for Axios / API responses.
 *
 * Replaces raw HTTP status strings (like "Request failed with status code 403")
 * with understandable, role-appropriate messages while preserving backend
 * validation details (400 / 409 / 422) and keeping 401 separate from 403.
 */

const RAW_AXIOS_STATUS_RE = /^Request failed with status code \d+$/i;

export const extractApiDetail = (err) => {
  const detail = err?.response?.data?.detail;

  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim();
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0];
    if (typeof first === 'string' && first.trim()) return first.trim();
    if (first && typeof first.msg === 'string' && first.msg.trim()) {
      return first.msg.trim();
    }
  }

  return '';
};

export const getFriendlyErrorMessage = (
  err,
  fallback = 'Something went wrong. Please try again.'
) => {
  if (!err) return fallback;

  const status = err?.response?.status;
  const detail = extractApiDetail(err);

  if (status === 401) {
    return detail || 'Your session has expired. Please log in again.';
  }

  if (status === 403) {
    if (detail) {
      // Keep specific, human-readable backend 403 messages (e.g. account inactive,
      // email verification required, or explicit role restriction).
      return detail;
    }
    return "You don't have permission to perform this action.";
  }

  if (status === 404) {
    return detail || 'The requested record could not be found.';
  }

  if (status === 429) {
    return detail || 'Too many requests. Please wait a moment and try again.';
  }

  if (detail) {
    return detail;
  }

  if (
    typeof err.message === 'string' &&
    err.message.trim() &&
    !RAW_AXIOS_STATUS_RE.test(err.message.trim())
  ) {
    return err.message.trim();
  }

  return fallback;
};
