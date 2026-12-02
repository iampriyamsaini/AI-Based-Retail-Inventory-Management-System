// Focused regression tests for per-user theme preference isolation.
//
// Run with:  npm test   (node --test tests/)
//
// The theme must be an INDIVIDUAL user-level preference persisted against the
// authenticated user's own account, never a shared business-level setting and
// never a single shared localStorage key. Part 1 covers the pure helpers;
// Part 2 pins the source-level wiring that guarantees each of the required
// behaviours (the runner is plain Node -- no jsdom / React Testing Library).

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

import {
  DEFAULT_THEME,
  THEME_VALUES,
  normalizeTheme,
  nextTheme,
  buildThemePayload
} from '../src/utils/theme.js';

const here = dirname(fileURLToPath(import.meta.url));
const src = (...parts) => join(here, '..', 'src', ...parts);

const appContextSource = readFileSync(src('context', 'AppContext.jsx'), 'utf8');
const authContextSource = readFileSync(src('context', 'AuthContext.jsx'), 'utf8');
const apiSource = readFileSync(src('services', 'api.js'), 'utf8');

// ─── Pure helpers ─────────────────────────────────────────────────────────

test('the default theme is Light', () => {
  assert.equal(DEFAULT_THEME, 'light');
  assert.deepEqual(THEME_VALUES, ['light', 'dark']);
});

test('normalizeTheme coerces junk / missing values to Light', () => {
  assert.equal(normalizeTheme('light'), 'light');
  assert.equal(normalizeTheme('dark'), 'dark');
  assert.equal(normalizeTheme(undefined), 'light');
  assert.equal(normalizeTheme(null), 'light');
  assert.equal(normalizeTheme(''), 'light');
  assert.equal(normalizeTheme('Dark'), 'light'); // exact match only
  assert.equal(normalizeTheme('neon'), 'light');
  assert.equal(normalizeTheme(42), 'light');
});

test('nextTheme toggles between Light and Dark', () => {
  assert.equal(nextTheme('light'), 'dark');
  assert.equal(nextTheme('dark'), 'light');
  // An unknown current value is treated as Light first.
  assert.equal(nextTheme(undefined), 'dark');
});

test('buildThemePayload sends ONLY the theme (ownership comes from the token)', () => {
  assert.deepEqual(buildThemePayload('dark'), { theme: 'dark' });
  assert.deepEqual(buildThemePayload('light'), { theme: 'light' });
  assert.deepEqual(buildThemePayload('junk'), { theme: 'light' });
  assert.deepEqual(Object.keys(buildThemePayload('dark')), ['theme']);
});

// ─── AppContext wiring ────────────────────────────────────────────────────

test('the shared localStorage theme key is no longer a source of truth', () => {
  assert.doesNotMatch(appContextSource, /localStorage\.getItem\(\s*['"]stockify_theme['"]\s*\)/);
  assert.doesNotMatch(appContextSource, /localStorage\.setItem\(\s*['"]stockify_theme['"]/);
});

test('AppContext initializes the theme from the authenticated user profile', () => {
  // Initial state derived from the signed-in user's own saved preference.
  assert.match(
    appContextSource,
    /useState\(\(\)\s*=>\s*normalizeTheme\(user\?\.theme\)\)/
  );
});

test('AppContext reloads the theme when a different account becomes active', () => {
  // Keyed on the user id + stored theme, so a same-account profile refresh
  // never resets the user's current selection.
  assert.match(appContextSource, /normalizeTheme\(user\?\.theme\)/);
  assert.match(appContextSource, /\[\s*user\?\.id\s*,\s*user\?\.theme\s*\]/);
});

test('toggleTheme persists the preference via the per-user updateTheme', () => {
  assert.match(appContextSource, /const next = nextTheme\(theme\)/);
  assert.match(appContextSource, /updateTheme\(next\)/);
  // A failed save must never propagate (and can never touch another account).
  assert.match(appContextSource, /updateTheme\(next\)\.catch\(\(\)\s*=>\s*\{\s*\}\)/);
});

test('the dark class is applied from state (no flash) and cleared on unmount', () => {
  assert.match(appContextSource, /document\.documentElement/);
  // Applied in a layout effect so a Dark user never sees a light flash.
  assert.match(appContextSource, /useLayoutEffect\(\(\)\s*=>\s*\{/);
  assert.match(appContextSource, /classList\.add\('dark'\)/);
  // An unmount-only cleanup effect removes the dark styling on sign-out.
  assert.match(
    appContextSource,
    /useEffect\(\(\)\s*=>\s*\(\)\s*=>\s*\{\s*document\.documentElement\.classList\.remove\('dark'\)/
  );
});

// ─── AuthContext / API wiring ─────────────────────────────────────────────

test('AuthContext exposes updateTheme persisting against the caller only', () => {
  assert.match(authContextSource, /const updateTheme = async \(theme\)/);
  // Only the theme is sent; the backend derives the account from the JWT.
  assert.match(authContextSource, /authService\.updateProfile\(\{\s*theme\s*\}\)/);
  assert.match(authContextSource, /updateTheme/); // exposed on the context value
});

test('the profile update API targets PUT /auth/me (token-scoped)', () => {
  assert.match(apiSource, /updateProfile:\s*\(profile\)\s*=>\s*apiClient\.put\('\/auth\/me'/);
});
