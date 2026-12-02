// Focused tests for the client-side password-policy helpers that back the
// Forgot Password and Change Password forms.
//
// Run with:  npm test   (node --test tests/)
//
// The backend re-enforces every rule authoritatively; these tests pin the
// inline validation the UI shows before submitting.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PASSWORD_POLICY_MESSAGE,
  MIN_PASSWORD_LENGTH,
  validatePasswordPolicy,
  isValidEmail
} from '../src/utils/passwordPolicy.js';

// ─── Password policy ─────────────────────────────────────────────────────

test('accepts a password that satisfies every rule', () => {
  assert.equal(validatePasswordPolicy('Str0ng!Pass'), '');
  assert.equal(validatePasswordPolicy('Abcdef1!'), '');
});

test('rejects passwords shorter than the minimum length', () => {
  assert.equal(MIN_PASSWORD_LENGTH, 8);
  assert.match(validatePasswordPolicy('Ab1!'), /at least 8 characters/);
  assert.match(validatePasswordPolicy(''), /at least 8 characters/);
});

test('requires an uppercase letter', () => {
  assert.equal(validatePasswordPolicy('str0ng!pass'), PASSWORD_POLICY_MESSAGE);
});

test('requires a lowercase letter', () => {
  assert.equal(validatePasswordPolicy('STR0NG!PASS'), PASSWORD_POLICY_MESSAGE);
});

test('requires a number', () => {
  assert.equal(validatePasswordPolicy('Strong!Pass'), PASSWORD_POLICY_MESSAGE);
});

test('requires a special symbol', () => {
  assert.equal(validatePasswordPolicy('Str0ngPass'), PASSWORD_POLICY_MESSAGE);
});

test('never throws on non-string input', () => {
  assert.match(validatePasswordPolicy(null), /at least 8 characters/);
  assert.match(validatePasswordPolicy(undefined), /at least 8 characters/);
  assert.equal(validatePasswordPolicy('Abcdef1!'), '');
});

// ─── Email validation ────────────────────────────────────────────────────

test('accepts well-formed email addresses', () => {
  assert.equal(isValidEmail('owner@yourstore.com'), true);
  assert.equal(isValidEmail('  owner@yourstore.com  '), true);
});

test('rejects malformed email addresses', () => {
  assert.equal(isValidEmail(''), false);
  assert.equal(isValidEmail('owner'), false);
  assert.equal(isValidEmail('owner@'), false);
  assert.equal(isValidEmail('owner@store'), false);
  assert.equal(isValidEmail('a b@store.com'), false);
  assert.equal(isValidEmail(null), false);
  assert.equal(isValidEmail(undefined), false);
});
