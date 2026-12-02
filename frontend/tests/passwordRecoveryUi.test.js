// Focused regression tests for the password-recovery / password-change UI.
//
// Run with:  npm test   (node --test tests/)
//
// These are source-level assertions: the project's test runner is plain Node
// (no jsdom / React Testing Library), so they pin the exact behaviours that the
// three fixes introduced without needing a DOM renderer.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const src = (...parts) => join(here, '..', 'src', ...parts);

const forgotPasswordSource = readFileSync(src('pages', 'ForgotPassword.jsx'), 'utf8');
const loginSource = readFileSync(src('pages', 'Login.jsx'), 'utf8');
const settingsSource = readFileSync(src('pages', 'Settings.jsx'), 'utf8');
const authCssSource = readFileSync(src('pages', 'Auth.css'), 'utf8');
const authStorageSource = readFileSync(src('services', 'authStorage.js'), 'utf8');
const apiSource = readFileSync(src('services', 'api.js'), 'utf8');

const SUCCESS_MESSAGE =
  'Password changed successfully. Please log in again with your new password.';

// â”€â”€â”€ Fix 2: generic message placement on the recovery pages â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

test('the generic inbox message is rendered ONLY on the OTP step', () => {
  // Gated by the OTP step.
  assert.match(forgotPasswordSource, /step === 'otp' && message/);
  // The previous unconditional render must be gone.
  assert.doesNotMatch(forgotPasswordSource, /\{message && \(/);
});

test('the OTP-step inbox message uses the smaller note class', () => {
  assert.match(
    forgotPasswordSource,
    /className="st-message st-verify-success st-verify-note"/
  );
  // The reduced size lives in a modifier, keeping the shared rule intact.
  assert.match(authCssSource, /\.st-verify-success\.st-verify-note\s*\{/);
});

test('the Set New Password step still renders its own heading', () => {
  assert.match(
    forgotPasswordSource,
    /step === 'reset' \? 'Set New Password' : 'Reset Your Password'/
  );
});

test('the shared OTP delivery limit fields drive the restriction UI', () => {
  // Initial request and resend both honour the backend limit flag.
  assert.match(forgotPasswordSource, /data\?\.otpLimitReached/);
  assert.match(forgotPasswordSource, /data\.restrictionMessage/);
  // Reaching the limit keeps the user on the OTP page (resend path).
  assert.match(
    forgotPasswordSource,
    /You can request a maximum of 3 password reset codes within 24 hours/
  );
});

// â”€â”€â”€ Fix 3: success message on the Login page after a change â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

test('Login shows the exact password-changed success message', () => {
  assert.match(
    loginSource,
    /'Password changed successfully\. Please log in again with your new password\.'/
  );
  assert.match(loginSource, /location\.state\?\.passwordChanged/);
  // The banner is surfaced through the visible success notice.
  assert.match(loginSource, /className="st-success"/);
});

test('a successful change redirects to Login and clears the session', () => {
  assert.match(settingsSource, /clearSession\(\)/);
  assert.match(settingsSource, /state: \{ passwordChanged: true \}/);
});

// â”€â”€â”€ Req 1: the success banner must SURVIVE the session clear + redirect â”€â”€â”€

test('authStorage exposes a one-shot success notice backed by sessionStorage', () => {
  // A dedicated key, deliberately separate from the token/profile keys.
  assert.match(authStorageSource, /const SUCCESS_KEY = 'stockify_auth_success'/);
  assert.match(authStorageSource, /setSuccessNotice:\s*\(message\) => \{/);
  assert.match(authStorageSource, /getSuccessNotice:\s*\(\) =>/);
  assert.match(authStorageSource, /clearSuccessNotice:\s*\(\) => \{/);
  assert.match(authStorageSource, /sessionStorage\.setItem\(SUCCESS_KEY, message\)/);
  assert.match(authStorageSource, /sessionStorage\.getItem\(SUCCESS_KEY\)/);
  assert.match(authStorageSource, /sessionStorage\.removeItem\(SUCCESS_KEY\)/);
});

test('the success notice is NOT wiped by clearAll (survives the session clear)', () => {
  // clearAll only removes the auth keys, so the notice outlives clearSession().
  const clearAll = authStorageSource.slice(
    authStorageSource.indexOf('clearAll:')
  );
  assert.doesNotMatch(clearAll, /SUCCESS_KEY/);
  assert.match(clearAll, /sessionStorage\.removeItem\(TOKEN_KEY\)/);
  assert.match(clearAll, /sessionStorage\.removeItem\(REFRESH_KEY\)/);
});

test('Settings stashes the exact message in sessionStorage before redirecting', () => {
  // The banner is written to sessionStorage (not only router state), so it
  // reliably survives clearing the session and the redirect off the page.
  assert.match(settingsSource, /authStorage\.setSuccessNotice\(/);
  assert.ok(
    settingsSource.includes(`'${SUCCESS_MESSAGE}'`),
    'Settings must store the exact required success message'
  );
  const writeIndex = settingsSource.indexOf('authStorage.setSuccessNotice(');
  const navigateIndex = settingsSource.indexOf("navigate('/login'", writeIndex);
  assert.ok(writeIndex > -1 && navigateIndex > writeIndex,
    'the notice must be written before navigating to /login');
});

test('Login reads the stored notice without consuming it, then clears it on mount', () => {
  // Read non-destructively inside the useState initializer so a StrictMode
  // double-render cannot drop the banner before it is displayed.
  assert.match(loginSource, /authStorage\.getSuccessNotice\(\)/);
  assert.doesNotMatch(loginSource, /authStorage\.takeSuccessNotice\(\)/);
  // Cleared once the screen has mounted (one-shot behaviour).
  assert.match(loginSource, /useEffect\(\(\) => \{\s*authStorage\.clearSuccessNotice\(\);\s*\}, \[\]\)/);
});

// â”€â”€â”€ Change-limit UX: check the cap BEFORE opening the form â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const openChangePasswordSource = settingsSource.slice(
  settingsSource.indexOf('const openChangePassword'),
  settingsSource.indexOf('const handleChangePassword')
);

test('authService exposes a password-change status pre-check endpoint', () => {
  assert.match(apiSource, /getPasswordChangeStatus:\s*\(\) =>/);
  assert.match(apiSource, /apiClient\.get\('\/auth\/password-change-status'\)/);
});

test('opening Change Password checks the backend limit first', () => {
  // The handler is async and asks the backend before showing the form.
  assert.match(settingsSource, /const openChangePassword = async \(\) => \{/);
  assert.match(openChangePasswordSource, /await authService\.getPasswordChangeStatus\(\)/);
  assert.match(openChangePasswordSource, /response\.data\?\.restricted/);
  // The cap is checked before the modal is opened.
  assert.ok(
    openChangePasswordSource.indexOf('getPasswordChangeStatus') <
      openChangePasswordSource.indexOf('setIsChangePasswordOpen(true)'),
    'the limit must be checked before the form is opened'
  );
});

test('a restricted user sees the restriction inline, never as a toast', () => {
  // The restriction branch sets the inline message and returns before opening.
  assert.match(openChangePasswordSource, /setChangePasswordRestriction\(/);
  assert.match(openChangePasswordSource, /response\.data\.message/);
  assert.match(openChangePasswordSource, /return;/);
  // The restriction must NOT be shown as a toast any more.
  assert.doesNotMatch(openChangePasswordSource, /addToast\(/);
});

test('the restriction is rendered inline between Upload Image and Change Password', () => {
  const blockIndex = settingsSource.indexOf('{changePasswordRestriction && (');
  const uploadIndex = settingsSource.indexOf("'Upload Image'");
  const changeIndex = settingsSource.indexOf('onClick={openChangePassword}');

  assert.ok(blockIndex > -1, 'the inline restriction block must exist');
  assert.ok(
    uploadIndex > -1 && uploadIndex < blockIndex,
    'the restriction must sit below the Upload Image button'
  );
  assert.ok(
    changeIndex > -1 && blockIndex < changeIndex,
    'the restriction must sit immediately above the Change Password link'
  );
  // Rendered as an accessible alert with the existing Stockify alert styling.
  const block = settingsSource.slice(blockIndex, blockIndex + 400);
  assert.match(block, /role="alert"/);
  assert.match(block, /text-rose-700 dark:text-rose-300/);
});

test('the restriction is cleared once the user is eligible again', () => {
  const clearIndex = openChangePasswordSource.indexOf(
    "setChangePasswordRestriction('')"
  );
  const openIndex = openChangePasswordSource.indexOf('setIsChangePasswordOpen(true)');
  assert.ok(
    clearIndex > -1 && clearIndex < openIndex,
    'the restriction must be cleared before the form opens'
  );
});

test('a failed pre-check falls through so the backend stays authoritative', () => {
  // The catch block must not `return` â€” a failed check still opens the form
  // and lets the backend enforce the cap on submit.
  const catchBlock = openChangePasswordSource.slice(
    openChangePasswordSource.indexOf('} catch {'),
    openChangePasswordSource.indexOf('setChangePasswordForm')
  );
  assert.match(catchBlock, /catch \{/);
  assert.doesNotMatch(catchBlock, /return;/);
});

// â”€â”€â”€ Enter-key submission in the Change Password form â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

const handleChangePasswordSource = settingsSource.slice(
  settingsSource.indexOf('const handleChangePassword'),
  settingsSource.indexOf('const [avatarCropFile')
);

test('the Change Password fields are wrapped in a real <form>', () => {
  // A single form element links the three fields to one submit path.
  assert.match(
    settingsSource,
    /<form\s+onSubmit=\{\(e\) => \{\s*e\.preventDefault\(\);\s*handleChangePassword\(\);\s*\}\}/
  );
  const formStart = settingsSource.indexOf('<form');
  const formEnd = settingsSource.indexOf('</form>', formStart);
  assert.ok(formStart > -1 && formEnd > formStart, 'a <form> must wrap the fields');
  const form = settingsSource.slice(formStart, formEnd);
  for (const field of ['currentPassword', 'newPassword', 'confirmPassword']) {
    assert.ok(
      form.includes(`changePasswordForm.${field}`),
      `the ${field} input must live inside the form so Enter submits it`
    );
  }
});

test('Enter submits through the existing handler and the button is type="submit"', () => {
  // The action button is a real submit button driven by the form's onSubmit...
  assert.match(settingsSource, /type="submit"[\s\S]*?Change Password/);
  // ...so the handler is never wired as a direct onClick (no second submit path).
  assert.doesNotMatch(settingsSource, /onClick=\{handleChangePassword\}/);
  assert.doesNotMatch(handleChangePasswordSource, /onClick=/);
});

test('duplicate submissions are prevented while a request is in progress', () => {
  // The handler bails out early if a change is already in flight.
  assert.match(handleChangePasswordSource, /if \(isChangingPassword\) return;/);
  // And the submit button is disabled while the request runs.
  assert.match(settingsSource, /type="submit"\s+disabled=\{isChangingPassword\}/);
});

// â”€â”€â”€ Enter-key focus chaining across the three fields â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

test('Enter in Current Password focuses New Password instead of submitting', () => {
  const currentInput = settingsSource.slice(
    settingsSource.indexOf('type={showCurrentPassword'),
    settingsSource.indexOf('placeholder="Enter your current password"')
  );
  assert.match(currentInput, /if \(e\.key === 'Enter'\)/);
  assert.match(currentInput, /e\.preventDefault\(\)/);
  assert.match(currentInput, /newPasswordInputRef\.current\?\.focus\(\)/);
  // It must not submit.
  assert.doesNotMatch(currentInput, /handleChangePassword/);
});

test('Enter in New Password focuses Confirm New Password instead of submitting', () => {
  const newInput = settingsSource.slice(
    settingsSource.indexOf('ref={newPasswordInputRef}'),
    settingsSource.indexOf('placeholder="Enter your new password"')
  );
  assert.match(newInput, /if \(e\.key === 'Enter'\)/);
  assert.match(newInput, /e\.preventDefault\(\)/);
  assert.match(newInput, /confirmPasswordInputRef\.current\?\.focus\(\)/);
  assert.doesNotMatch(newInput, /handleChangePassword/);
});

test('Enter in Confirm New Password submits via the existing form handler', () => {
  const confirmInput = settingsSource.slice(
    settingsSource.indexOf('ref={confirmPasswordInputRef}'),
    settingsSource.indexOf('placeholder="Re-enter your new password"')
  );
  // No keydown override â†’ the browser performs the native form submit.
  assert.doesNotMatch(confirmInput, /onKeyDown/);
  // ...and that form still submits through the existing handler.
  assert.match(
    settingsSource,
    /<form\s+onSubmit=\{\(e\) => \{\s*e\.preventDefault\(\);\s*handleChangePassword\(\);\s*\}\}/
  );
});
