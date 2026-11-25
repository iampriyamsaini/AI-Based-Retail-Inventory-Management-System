
import React, { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { Eye, EyeOff, Lock, Mail } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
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
    const [error, setError] = useState('');

    const change = (key, value) => {
        setForm(prev => ({ ...prev, [key]: value }));
        setError('');
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setError('');
        setLoading(true);

        try {
            await login(form);
            const destination = location.state?.from?.pathname || '/';
            navigate(destination, { replace: true });
        } catch (err) {
            setError(
                err.response?.data?.detail ||
                'Login failed. Please check your email and password.'
            );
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

                <button className="st-submit" type="submit" disabled={loading}>
                    {loading ? 'Signing in...' : 'Sign In'}
                </button>

                <p className="st-alt">
                    Don't have an account? <Link to="/register">Create Account</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
