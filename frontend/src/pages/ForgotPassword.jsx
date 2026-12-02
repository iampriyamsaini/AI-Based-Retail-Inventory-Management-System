
import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Eye, EyeOff, KeyRound, Lock, Mail, ShieldCheck } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { getFriendlyErrorMessage } from '../utils/errorMessages';
import {
    validatePasswordPolicy,
    isValidEmail
} from '../utils/passwordPolicy';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';

// The exact message the backend returns for every submission (registered or
// not). Shown verbatim so the UI never hints at whether an account exists.
const GENERIC_INBOX_MESSAGE =
    'If an account is registered with this email address, you will receive a password reset code shortly. Please check your inbox and spam folder.';

// Fallback copy for the shared rolling-24h OTP delivery limit. The backend
// always sends the accurate remaining time in `restrictionMessage`.
const GENERIC_LIMIT_MESSAGE =
    'You can request a maximum of 3 password reset codes within 24 hours.';

export const ForgotPassword = () => {
    const { forgotPassword, verifyResetOTP, resendResetOTP, resetPassword } =
        useAuth();
    const navigate = useNavigate();

    // email -> otp -> reset (eligible), 'restricted' (inside the 15-day rule)
    const [step, setStep] = useState('email');

    const [email, setEmail] = useState('');
    const [otp, setOtp] = useState('');
    const [recoveryToken, setRecoveryToken] = useState('');
    const [newPassword, setNewPassword] = useState('');
    const [confirmPassword, setConfirmPassword] = useState('');

    const [showPassword, setShowPassword] = useState(false);
    const [showConfirm, setShowConfirm] = useState(false);

    const [loading, setLoading] = useState(false);
    const [resending, setResending] = useState(false);
    const [message, setMessage] = useState('');
    const [error, setError] = useState('');
    const [restrictionMessage, setRestrictionMessage] = useState('');

    const handleRequest = async (e) => {
        e.preventDefault();
        setError('');
        setMessage('');

        if (!isValidEmail(email)) {
            setError('Please enter a valid email address.');
            return;
        }

        setLoading(true);

        try {
            const data = await forgotPassword(email.trim());

            // Shared rolling-24h limit reached: show the restriction right away
            // without opening the OTP page or sending another code.
            if (data?.otpLimitReached) {
                setRestrictionMessage(
                    data.restrictionMessage || GENERIC_LIMIT_MESSAGE
                );
                setStep('restricted');
                return;
            }

            // Always the same generic response, whatever the account state.
            setMessage(data?.message || GENERIC_INBOX_MESSAGE);
            setOtp('');
            setStep('otp');
        } catch (err) {
            // Even a network failure must not change the generic guidance.
            setError(getFriendlyErrorMessage(err, 'Something went wrong. Please try again.'));
        } finally {
            setLoading(false);
        }
    };

    const handleVerify = async (e) => {
        e.preventDefault();
        setError('');

        if (!/^\d{6}$/.test(otp)) {
            setError('Please enter the 6-digit code.');
            return;
        }

        setLoading(true);

        try {
            const data = await verifyResetOTP(email.trim(), otp);

            if (data?.restricted) {
                setRestrictionMessage(data.message || '');
                setStep('restricted');
                return;
            }

            if (!data?.recoveryToken) {
                setError('We could not verify this code. Please request a new one.');
                return;
            }

            setRecoveryToken(data.recoveryToken);
            setStep('reset');
        } catch (err) {
            setError(
                getFriendlyErrorMessage(
                    err,
                    'Invalid or expired verification code. Please request a new one.'
                )
            );
        } finally {
            setLoading(false);
        }
    };

    const handleResend = async () => {
        setError('');
        setMessage('');
        setResending(true);

        try {
            const data = await resendResetOTP(email.trim());

            // Sharing the same rolling-24h counter as the initial request, the
            // resend can be refused once 3 codes have been delivered. Keep the
            // user on the OTP page and show the restriction message.
            if (data?.otpLimitReached) {
                setRestrictionMessage(
                    data.restrictionMessage || GENERIC_LIMIT_MESSAGE
                );
                return;
            }

            setMessage(data?.message || GENERIC_INBOX_MESSAGE);
        } catch (err) {
            setError(getFriendlyErrorMessage(err, 'Unable to resend the code. Please try again.'));
        } finally {
            setResending(false);
        }
    };

    const handleReset = async (e) => {
        e.preventDefault();
        setError('');

        const policyError = validatePasswordPolicy(newPassword);

        if (policyError) {
            setError(policyError);
            return;
        }

        if (newPassword !== confirmPassword) {
            setError('Passwords do not match.');
            return;
        }

        setLoading(true);

        try {
            await resetPassword({
                email: email.trim(),
                recoveryToken,
                newPassword,
                confirmPassword
            });

            navigate('/login', {
                replace: true,
                state: { passwordReset: true }
            });
        } catch (err) {
            setError(
                getFriendlyErrorMessage(
                    err,
                    'We could not reset your password. Please start again.'
                )
            );
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout>
            <form className="st-form" onSubmit={
                step === 'email' ? handleRequest
                    : step === 'otp' ? handleVerify
                        : handleReset
            }>
                <AuthBrand />

                <div className="flex items-center justify-center mb-4">
                    <div className="w-14 h-14 rounded-2xl bg-emerald-50 flex items-center justify-center">
                        <KeyRound className="w-7 h-7 text-emerald-600" />
                    </div>
                </div>

                <h2>{step === 'reset' ? 'Set New Password' : 'Reset Your Password'}</h2>

                <p className="st-sub">
                    {step === 'email' &&
                        'Enter your registered email address and we will send you a reset code.'}
                    {step === 'otp' &&
                        'Enter the 6-digit reset code we sent to your email address.'}
                    {step === 'reset' &&
                        'Choose a new password for your account.'}
                    {step === 'restricted' && 'Your password reset is temporarily unavailable.'}
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        <span>{error}</span>
                    </p>
                )}

                {/* Generic inbox guidance: OTP verification page only. */}
                {step === 'otp' && message && (
                    <p className="st-message st-verify-success st-verify-note" role="status">
                        {message}
                    </p>
                )}

                {step === 'restricted' && (
                    <>
                        <div className="st-warning" role="alert">
                            <p style={{ margin: 0 }}>
                                {restrictionMessage}
                            </p>
                        </div>
                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </>
                )}

                {step === 'email' && (
                    <>
                        <AuthField label="Email Address" id="forgot-email">
                            <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="forgot-email"
                                type="email"
                                autoComplete="email"
                                placeholder="you@yourstore.com"
                                value={email}
                                onChange={e => {
                                    setEmail(e.target.value);
                                    setError('');
                                }}
                                required
                            />
                        </AuthField>

                        <button
                            className="st-submit"
                            type="submit"
                            disabled={loading}
                        >
                            {loading ? 'Sending...' : 'Reset Password'}
                        </button>
                    </>
                )}

                {step === 'otp' && (
                    <>
                        {restrictionMessage && (
                            <div className="st-warning" role="alert">
                                <p style={{ margin: 0 }}>{restrictionMessage}</p>
                            </div>
                        )}

                        <AuthField label="Reset Code" id="forgot-otp">
                            <ShieldCheck className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="forgot-otp"
                                type="text"
                                inputMode="numeric"
                                autoComplete="one-time-code"
                                maxLength={6}
                                placeholder="Enter 6-digit code"
                                value={otp}
                                onChange={e => {
                                    setOtp(e.target.value.replace(/\D/g, '').slice(0, 6));
                                    setError('');
                                }}
                                required
                            />
                        </AuthField>

                        <button
                            className="st-submit"
                            type="submit"
                            disabled={loading || !/^\d{6}$/.test(otp)}
                        >
                            {loading ? 'Verifying...' : 'Verify Code'}
                        </button>

                        <p className="st-alt">
                            Didn't receive the code?{' '}
                            <button
                                type="button"
                                onClick={handleResend}
                                disabled={resending}
                            >
                                {resending ? 'Sending...' : 'Resend Code'}
                            </button>
                        </p>

                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </>
                )}

                {step === 'reset' && (
                    <>
                        <AuthField label="New Password" id="reset-new-password">
                            <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="reset-new-password"
                                type={showPassword ? 'text' : 'password'}
                                autoComplete="new-password"
                                placeholder="Enter new password"
                                value={newPassword}
                                onChange={e => {
                                    setNewPassword(e.target.value);
                                    setError('');
                                }}
                                required
                            />
                            <button
                                type="button"
                                className="st-eye"
                                onClick={() => setShowPassword(prev => !prev)}
                                aria-label={showPassword ? 'Hide password' : 'Show password'}
                            >
                                {showPassword
                                    ? <EyeOff className="w-4 h-4" />
                                    : <Eye className="w-4 h-4" />}
                            </button>
                        </AuthField>

                        <AuthField label="Confirm New Password" id="reset-confirm-password">
                            <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="reset-confirm-password"
                                type={showConfirm ? 'text' : 'password'}
                                autoComplete="new-password"
                                placeholder="Re-enter new password"
                                value={confirmPassword}
                                onChange={e => {
                                    setConfirmPassword(e.target.value);
                                    setError('');
                                }}
                                required
                            />
                            <button
                                type="button"
                                className="st-eye"
                                onClick={() => setShowConfirm(prev => !prev)}
                                aria-label={showConfirm ? 'Hide password' : 'Show password'}
                            >
                                {showConfirm
                                    ? <EyeOff className="w-4 h-4" />
                                    : <Eye className="w-4 h-4" />}
                            </button>
                        </AuthField>

                        <button
                            className="st-submit"
                            type="submit"
                            disabled={loading}
                        >
                            {loading ? 'Resetting...' : 'Reset Password'}
                        </button>
                    </>
                )}
            </form>
        </AuthLayout>
    );
};
