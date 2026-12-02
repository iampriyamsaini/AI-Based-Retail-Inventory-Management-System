// Per-user UI theme preference helpers.
//
// The theme is an INDIVIDUAL user preference. It is persisted against the
// authenticated user's own MongoDB record and loaded from their profile once
// authentication is established. It is NEVER read from, or written to, a
// single shared localStorage key -- doing so would leak one account's theme
// into any other account signing in on the same browser (even within the same
// business).

export const DEFAULT_THEME = 'light';

export const THEME_VALUES = ['light', 'dark'];

// Coerce any stored / backend value to a valid theme, defaulting to Light.
export const normalizeTheme = (value) => (
  THEME_VALUES.includes(value) ? value : DEFAULT_THEME
);

// The theme a user gets when they toggle from the current one.
export const nextTheme = (current) => (
  normalizeTheme(current) === 'dark' ? 'light' : 'dark'
);

// The exact payload sent to PUT /auth/me. The backend derives the owning
// account from the bearer token, so only the theme itself is ever sent.
export const buildThemePayload = (theme) => ({
  theme: normalizeTheme(theme)
});
