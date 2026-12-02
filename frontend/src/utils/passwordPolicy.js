/**
 * The Stockify password policy, mirrored from the backend so the recovery and
 * change-password forms can validate before submitting. The backend re-checks
 * every rule authoritatively; this only drives the inline errors.
 *
 * Run with:  npm test   (node --test tests/)
 */

export const PASSWORD_POLICY_MESSAGE =
  'Password must contain at least one uppercase letter, one lowercase letter, one number and one special symbol.';

export const MIN_PASSWORD_LENGTH = 8;

/**
 * Returns an error message for the first rule the password breaks, or an empty
 * string when it satisfies the whole policy.
 */
export const validatePasswordPolicy = (password) => {
  const value = typeof password === 'string' ? password : '';

  if (value.length < MIN_PASSWORD_LENGTH) {
    return `Password must be at least ${MIN_PASSWORD_LENGTH} characters.`;
  }

  if (
    !/[A-Z]/.test(value) ||
    !/[a-z]/.test(value) ||
    !/\d/.test(value) ||
    !/[^A-Za-z0-9\s]/.test(value)
  ) {
    return PASSWORD_POLICY_MESSAGE;
  }

  return '';
};

export const isValidEmail = (email) =>
  typeof email === 'string' &&
  /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
