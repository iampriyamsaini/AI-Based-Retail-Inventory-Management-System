
import React, { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Mail, ShieldCheck, KeyRound } from 'lucide-react';
import { authService } from '../services/api';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';

const describeError = (err, fallback) => {
    const detail = err.response?.data?.detail;
    return typeof detail === 'string' ? detail : fallback;
};

export const RecoverBusiness = () => {
    const location = useLocation();
    const navigate = useNavigate();

    const [email, setEmail] = useState(location.state?.email || '');
    const [otp, setOtp] = useState('');
    // 'email' -> collect the address, 'otp' -> verify the code, 'done' -> restored
    const [step, setStep] = useState('email');
    const [loading, setLoading] = useState(false);
    const [resending, setResending] = useState(false);
    const [message, setMessage] = useState('');
    const [error, setError] = useState('');
    const [expired, setExpired] = useState(false);

    // Owner context handed off from the Sign In page. The email, the exact
    // warning copy and the deadline all come from the backend's
    // ``business_pending_deletion`` login response — nothing is inferred here.
    const ownerContext = Boolean(location.state?.email);
    const ownerMessage =
        location.state?.message ||
        'Your business is scheduled for deletion. You can recover it before the recovery period expires.';
    const ownerDeadline = location.state?.deadline || '';

    // Render the server-provided recovery deadline as
    // "DD/MM/YYYY at HH:MM:SS AM/PM". The deadline always comes from the
    // backend; nothing is calculated on the client.
    const formatDeadline = (iso) => {
        if (!iso) return '';
        const date = new Date(iso);
        if (Number.isNaN(date.getTime())) return '';

        const pad = (value) => String(value).padStart(2, '0');
        let hours = date.getHours();
        const meridiem = hours >= 12 ? 'PM' : 'AM';
        hours = hours % 12 || 12;

        return (
            `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/` +
            `${date.getFullYear()} at ${pad(hours)}:${pad(date.getMinutes())}:` +
            `${pad(date.getSeconds())} ${meridiem}`
        );
    };

    const startRecovery = async ({ resetStep }) => {
        setError('');

        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
            setError('Please enter the email address you registered with.');
            return;
        }

        if (resetStep) {
            setResending(true);
        } else {
            setLoading(true);
        }

        try {
            const response = await authService.requestBusinessRecovery(
                email.trim()
            );

            if (response.data?.expired) {
                setExpired(true);
                setMessage(response.data.message || '');
                return;
            }

            setStep('otp');
            setMessage(
                response.data?.message ||
                'If this email belongs to a business pending deletion, a recovery code has been sent.'
            );
        } catch (err) {
            setError(
                describeError(
                    err,
                    'Unable to send a recovery code. Please try again later.'
                )
            );
        } finally {
            setLoading(false);
            setResending(false);
        }
    };

    const handleRequestCode = (e) => {
        e.preventDefault();
        startRecovery({ resetStep: false });
    };

    const handleResend = () => startRecovery({ resetStep: true });

    const handleConfirm = async (e) => {
        e.preventDefault();
        setError('');

        if (!/^\d{6}$/.test(otp)) {
            setError('Please enter the 6-digit recovery code.');
            return;
        }

        setLoading(true);

        try {
            const response = await authService.confirmBusinessRecovery(
                email.trim(),
                otp
            );
            setStep('done');
            setMessage(
                response.data?.message ||
                'Your business has been restored. You can now log in.'
            );
        } catch (err) {
            const status = err.response?.status;

            if (status === 410) {
                setExpired(true);
                setMessage(
                    describeError(
                        err,
                        'The 7-day recovery period has ended. This business can no longer be recovered.'
                    )
                );
                return;
            }

            setError(describeError(err, 'Invalid or expired recovery code.'));
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout>
            <div className="st-form st-verify-form">
                <AuthBrand />

                <div className="flex items-center justify-center mb-4">
                    <div className="w-14 h-14 rounded-2xl bg-emerald-50 flex items-center justify-center">
                        <ShieldCheck className="w-7 h-7 text-emerald-600" />
                    </div>
                </div>

                <h2>Recover Your Business</h2>
                <p className="st-sub">
                    Businesses scheduled for deletion can be restored within 7
                    days. Verify the registered email address to recover yours.
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        <span>{error}</span>
                    </p>
                )}

                {message && !error && (
                    <p className="st-message st-verify-success" role="status">
                        {message}
                    </p>
                )}

                {expired ? (
                    <>
                        <p className="st-sub">
                            The 7-day recovery window has ended and the business
                            data can no longer be restored. You can create a
                            fresh account with the same email and phone.
                        </p>

                        <Link
                            className="st-submit flex items-center justify-center"
                            to="/register"
                        >
                            Create a New Account
                        </Link>

                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </>
                ) : step === 'done' ? (
                    <>
                        <button
                            type="button"
                            className="st-submit"
                            onClick={() => navigate('/login', { replace: true })}
                        >
                            Go to Sign In
                        </button>

                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </>
                ) : step === 'otp' ? (
                    <form onSubmit={handleConfirm}>
                        <AuthField label="Recovery Code" id="recover-otp">
                            <KeyRound className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="recover-otp"
                                type="text"
                                inputMode="numeric"
                                autoComplete="one-time-code"
                                maxLength={6}
                                placeholder="Enter the 6-digit code"
                                value={otp}
                                onChange={e => {
                                    setOtp(
                                        e.target.value.replace(/\D/g, '').slice(0, 6)
                                    );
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
                            {loading ? 'Recovering...' : 'Recover Business'}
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
                    </form>
                ) : ownerContext ? (
                    <>
                        {/* Owner handed off from sign-in: one red warning with the
                            server-provided deadline and the green recovery action. */}
                        <div className="st-warning" role="alert">
                            <p style={{ margin: 0 }}>{ownerMessage}</p>

                            {ownerDeadline && (
                                <p style={{ margin: '6px 0 0', fontSize: 12 }}>
                                    Recovery is available until {formatDeadline(ownerDeadline)}
                                </p>
                            )}
                        </div>

                        <button
                            type="button"
                            className="st-recover-btn"
                            onClick={() => startRecovery({ resetStep: false })}
                            disabled={loading}
                        >
                            {loading ? 'Sending...' : 'Recover Business'}
                        </button>

                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </>
                ) : (
                    <form onSubmit={handleRequestCode}>
                        <AuthField label="Email Address" id="recover-email">
                            <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="recover-email"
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
                            {loading ? 'Sending...' : 'Send Recovery Code'}
                        </button>

                        <p className="st-alt">
                            <Link to="/login">Back to Sign In</Link>
                        </p>
                    </form>
                )}
            </div>
        </AuthLayout>
    );
};
