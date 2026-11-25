
import React, { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Mail, ShieldCheck } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';

export const VerifyEmail = () => {
    const { verifyEmail, resendOTP } = useAuth();
    const location = useLocation();
    const navigate = useNavigate();

    const [email, setEmail] = useState(location.state?.email || '');
    const [otp, setOtp] = useState('');
    const [loading, setLoading] = useState(false);
    const [resending, setResending] = useState(false);
    const [message, setMessage] = useState('');
    const [error, setError] = useState('');

    const handleVerify = async (e) => {
        e.preventDefault();
        setError('');
        setMessage('');

        if (!/^\d{6}$/.test(otp)) {
            setError('Please enter a valid 6-digit OTP.');
            return;
        }

        setLoading(true);

        try {
            await verifyEmail({ email, otp });
            navigate('/login', {
                replace: true,
                state: { email, verified: true }
            });
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Email verification failed. Please check your OTP.'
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
            const response = await resendOTP({ email });
            setMessage(
                response.message || 'OTP sent successfully. Please check your email.'
            );
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Unable to resend OTP. Please try again later.'
            );
        } finally {
            setResending(false);
        }
    };

    return (
        <AuthLayout>
            <form className="st-form st-verify-form" onSubmit={handleVerify}>
                <AuthBrand />

                <div className="flex items-center justify-center mb-4">
                    <div className="w-14 h-14 rounded-2xl bg-emerald-50 flex items-center justify-center">
                        <ShieldCheck className="w-7 h-7 text-emerald-600" />
                    </div>
                </div>

                <h2>Verify Your Email</h2>
                <p className="st-sub">
                    Enter the 6-digit verification code sent to your email address.
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        {error}
                    </p>
                )}

                {message && (
                    <p className="st-message st-verify-success" role="status">
                        {message}
                    </p>
                )}

                <AuthField label="Email Address" id="verify-email">
                    <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="verify-email"
                        type="email"
                        autoComplete="email"
                        placeholder="you@yourstore.com"
                        value={email}
                        onChange={e => setEmail(e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="6-Digit OTP" id="verify-otp">
                    <input
                        id="verify-otp"
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        maxLength={6}
                        placeholder="Enter verification code"
                        value={otp}
                        onChange={e => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        required
                    />
                </AuthField>

                <button
                    className="st-submit"
                    type="submit"
                    disabled={loading || !email.trim()}
                >
                    {loading ? 'Verifying...' : 'Verify Email'}
                </button>

                <p className="st-alt">
                    Didn't receive the code?{' '}
                    <button
                        type="button"
                        onClick={handleResend}
                        disabled={resending || !email.trim()}
                    >
                        {resending ? 'Sending...' : 'Resend OTP'}
                    </button>
                </p>

                <p className="st-alt">
                    <Link to="/login">Back to Sign In</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
