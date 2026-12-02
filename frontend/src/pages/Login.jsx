
import React, { useState, useEffect } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Eye, EyeOff, Lock, Mail } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { authStorage } from '../services/authStorage';
import { getDeviceTimezone } from '../utils/formatters';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';

export const Login = () => {
    const { login } = useAuth();
    const navigate = useNavigate();
    const location = useLocation();

    const [form, setForm] = useState({ email: '', password: '' });
    const [showPassword, setShowPassword] = useState(false);
    const [loading, setLoading] = useState(false);
    // Surface a one-shot message (e.g. an expired/revoked session) on arrival.
    const [error, setError] = useState(() => authStorage.takeNotice() || '');
    // A one-shot success notice shown after a password reset or change. The
    // change flow stores it in sessionStorage (read here without consuming, so
    // a StrictMode double-render cannot drop it) and it is cleared once this
    // screen has mounted.
    const [successNotice] = useState(() => {
        const stored = authStorage.getSuccessNotice();

        if (stored) {
            return stored;
        }

        if (location.state?.passwordReset) {
            return 'Your password has been reset. Please sign in with your new password.';
        }

        if (location.state?.passwordChanged) {
            return 'Password changed successfully. Please log in again with your new password.';
        }

        return '';
    });

    useEffect(() => {
        authStorage.clearSuccessNotice();
    }, []);

    // Structured 403 signal for a business that is pending permanent deletion
    // (recoverable) or already permanently deleted (guide to re-registration).
    const [deletionNotice, setDeletionNotice] = useState(null);

    const change = (key, value) => {
        setForm(prev => ({ ...prev, [key]: value }));
        setError('');
        setDeletionNotice(null);
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setError('');
        setDeletionNotice(null);
        setLoading(true);

        try {
            // Capture the device/browser IANA timezone so the profile keeps an
            // accurate local timezone (the phone number's country alone cannot
            // pin down an exact timezone).
            await login({ ...form, timezone: getDeviceTimezone() });
            const destination = location.state?.from?.pathname || '/';
            navigate(destination, { replace: true });
        } catch (err) {
            const detail = err.response?.data?.detail;

            if (detail && typeof detail === 'object') {
                // A verified owner of a business pending permanent deletion is
                // handed off to the dedicated recovery page. The sign-in page
                // itself never shows recovery UI to an owner. The decision is
                // driven purely by the backend response (no email heuristics).
                if (
                    detail.code === 'business_pending_deletion' &&
                    detail.canRecover === true
                ) {
                    navigate('/recover-business', {
                        replace: true,
                        state: {
                            email: form.email.trim(),
                            message: detail.message,
                            deadline: detail.recoveryDeadline
                        }
                    });
                    return;
                }

                // Manager/Staff of a pending business, or an already
                // permanently deleted business: keep the notice on sign-in.
                setDeletionNotice(detail);
            } else {
                setError(
                    detail ||
                    'Login failed. Please check your email and password.'
                );
            }
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout>
            <form className="st-form st-login-form" onSubmit={handleSubmit}>
                <AuthBrand />

                <h2>Welcome Back</h2>

                <p className="st-sub">
                    Sign in to continue managing your retail business.
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        <span>{error}</span>
                    </p>
                )}

                {successNotice && (
                    <div className="st-success" role="status">
                        <p style={{ margin: 0 }}>{successNotice}</p>
                    </div>
                )}

                {deletionNotice && (
                    deletionNotice.code === 'business_pending_deletion' ? (
                        // Shown only to Manager/Staff (owners are handed off to
                        // the recovery page), so there is one message and never
                        // a recovery action here.
                        <div className="st-warning" role="alert">
                            <p style={{ margin: 0 }}>
                                {deletionNotice.message ||
                                    'Your business is temporarily inactive. Please contact your business owner for assistance.'}
                            </p>
                        </div>
                    ) : (
                        <div className="st-success" role="status">
                            <p style={{ margin: 0 }}>
                                {deletionNotice.message ||
                                    'This account is unavailable.'}
                            </p>

                            {deletionNotice.code === 'business_deletion_completed' && (
                                <p className="st-alt" style={{ marginTop: 10 }}>
                                    <Link to="/register">Create a New Account</Link>
                                </p>
                            )}
                        </div>
                    )
                )}
                <AuthField label="Email Address" id="login-email">
                    <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="login-email"
                        type="email"
                        autoComplete="email"
                        placeholder="you@yourstore.com"
                        value={form.email}
                        onChange={e => change('email', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Password" id="login-password">
                    <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="login-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="current-password"
                        placeholder="Enter your password"
                        value={form.password}
                        onChange={e => change('password', e.target.value)}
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

                <div className="st-submit-row">
                    <Link to="/forgot-password" className="st-forgot-link">
                        Forgot password?
                    </Link>

                    <button className="st-submit" type="submit" disabled={loading}>
                        {loading ? 'Signing in...' : 'Sign In'}
                    </button>
                </div>

                <p className="st-alt">
                    Don't have an account? <Link to="/register">Create Account</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
