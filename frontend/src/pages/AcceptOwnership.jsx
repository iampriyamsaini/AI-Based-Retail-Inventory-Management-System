
import React, { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { Mail, User, ShieldCheck, Lock, Building2, Crown, CheckCircle2 } from 'lucide-react';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';
import { ownershipService } from '../services/api';
import { useAuth } from '../context/AuthContext';
import {
    getCountries,
    getCountryCallingCode,
    parsePhoneNumberFromString
} from 'libphonenumber-js/max';
import * as CountryFlags from 'country-flag-icons/react/3x2';

export const AcceptOwnership = () => {
    const [searchParams] = useSearchParams();
    const navigate = useNavigate();
    const { user, login, logout, refreshUser } = useAuth();
    const token = searchParams.get('token') || '';

    const countryNames = new Intl.DisplayNames(['en'], { type: 'region' });

    const countries = getCountries()
        .map(country => ({
            code: country,
            name: countryNames.of(country),
            callingCode: getCountryCallingCode(country)
        }))
        .sort((a, b) => a.name.localeCompare(b.name));

    const [transfer, setTransfer] = useState(null);
    const [checking, setChecking] = useState(true);
    const [checkError, setCheckError] = useState('');

    const [form, setForm] = useState({
        fullName: '',
        phone: '',
        password: '',
        confirmPassword: ''
    });
    const [signInPassword, setSignInPassword] = useState('');
    const [selectedCountry, setSelectedCountry] = useState('IN');
    const [isCountryOpen, setIsCountryOpen] = useState(false);
    const SelectedCountryFlag = CountryFlags[selectedCountry];
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [done, setDone] = useState(false);

    useEffect(() => {
        let isMounted = true;

        const loadTransfer = async () => {
            if (!token) {
                setCheckError('This ownership transfer link is missing its token.');
                setChecking(false);
                return;
            }

            try {
                const response = await ownershipService.getTransferDetails(token);

                if (isMounted) {
                    setTransfer(response.data);
                }
            } catch (err) {
                const detail = err.response?.data?.detail;

                if (isMounted) {
                    setCheckError(
                        typeof detail === 'string'
                            ? detail
                            : 'This ownership transfer is invalid, expired or has already been used.'
                    );
                }
            } finally {
                if (isMounted) setChecking(false);
            }
        };

        loadTransfer();

        return () => {
            isMounted = false;
        };
    }, [token]);

    const change = (key, value) => {
        setForm(prev => ({ ...prev, [key]: value }));
        setError('');
    };

    // Existing Stockify user, already signed in as the invited email.
    const signedInAsRecipient = Boolean(
        user && transfer && user.email?.toLowerCase() === transfer.email?.toLowerCase()
    );

    // Existing user who is signed in but with a different account.
    const signedInAsSomeoneElse = Boolean(
        user && transfer && user.email?.toLowerCase() !== transfer.email?.toLowerCase()
    );

    const finish = async () => {
        if (user) {
            try {
                await refreshUser();
            } catch {
                // Profile refresh is best-effort; navigation still proceeds.
            }
        }

        setDone(true);
    };

    // New recipient: create the account, verify email via the token and accept.
    const handleRegisterAndAccept = async (e) => {
        e.preventDefault();
        setError('');

        if (form.password !== form.confirmPassword) {
            setError('Passwords do not match.');
            return;
        }

        const phoneNumber = parsePhoneNumberFromString(form.phone, selectedCountry);

        if (!phoneNumber || !phoneNumber.isValid() || phoneNumber.country !== selectedCountry) {
            setError('Please enter a valid phone number for the selected country.');
            return;
        }

        setLoading(true);

        try {
            await ownershipService.acceptTransfer({
                token,
                fullName: form.fullName.trim(),
                phone: phoneNumber.number,
                password: form.password,
                confirmPassword: form.confirmPassword
            });

            navigate('/login', {
                replace: true,
                state: { email: transfer?.email, ownershipAccepted: true }
            });
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Unable to accept the ownership transfer. Please try again.'
            );
        } finally {
            setLoading(false);
        }
    };

    // Existing user, not signed in: sign in first, then accept.
    const handleSignInAndAccept = async (e) => {
        e.preventDefault();
        setError('');
        setLoading(true);

        try {
            await login({ email: transfer.email, password: signInPassword });
        } catch (err) {
            setLoading(false);
            setError(
                err.response?.data?.detail ||
                'Sign in failed. Please check your password and try again.'
            );
            return;
        }

        try {
            await ownershipService.acceptTransfer({ token });
            setSignInPassword('');
            await finish();
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Unable to accept the ownership transfer. Please try again.'
            );
        } finally {
            setLoading(false);
        }
    };

    // Existing user, already signed in as the recipient.
    const handleAcceptSignedIn = async () => {
        setError('');
        setLoading(true);

        try {
            await ownershipService.acceptTransfer({ token });
            await finish();
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Unable to accept the ownership transfer. Please try again.'
            );
        } finally {
            setLoading(false);
        }
    };

    const handleSwitchAccount = () => {
        logout();
        setSignInPassword('');
        setError('');
    };

    if (checking) {
        return (
            <AuthLayout>
                <div className="st-form">
                    <AuthBrand />
                    <h2>Checking Ownership Transfer</h2>
                    <p className="st-sub">Please wait while we validate your transfer link.</p>
                </div>
            </AuthLayout>
        );
    }

    if (checkError) {
        return (
            <AuthLayout>
                <div className="st-form">
                    <AuthBrand />
                    <h2>Transfer Unavailable</h2>
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        {checkError}
                    </p>
                    <p className="st-alt">
                        <Link to="/login">Back to Sign In</Link>
                    </p>
                </div>
            </AuthLayout>
        );
    }

    if (done) {
        return (
            <AuthLayout>
                <div className="st-form">
                    <AuthBrand />

                    <div className="flex items-center justify-center mb-4">
                        <div className="w-14 h-14 rounded-2xl bg-emerald-50 flex items-center justify-center">
                            <CheckCircle2 className="w-7 h-7 text-emerald-600" />
                        </div>
                    </div>

                    <h2>Ownership Transferred</h2>
                    <p className="st-sub">
                        You are now the Owner of <b>{transfer?.businessName || 'this business'}</b>.
                        The previous owner has been moved to Manager.
                    </p>

                    <button
                        className="st-submit"
                        type="button"
                        onClick={() => navigate('/', { replace: true })}
                    >
                        Go to Dashboard
                    </button>
                </div>
            </AuthLayout>
        );
    }

    return (
        <AuthLayout>
            <form
                className="st-form"
                onSubmit={
                    transfer.hasAccount
                        ? (signedInAsRecipient ? (e) => { e.preventDefault(); handleAcceptSignedIn(); } : handleSignInAndAccept)
                        : handleRegisterAndAccept
                }
            >
                <AuthBrand />

                <div className="flex items-center justify-center mb-4">
                    <div className="w-14 h-14 rounded-2xl bg-amber-50 flex items-center justify-center">
                        <Crown className="w-7 h-7 text-amber-500" />
                    </div>
                </div>

                <h2>Accept Ownership</h2>
                <p className="st-sub">
                    You have been invited to become the Owner of <b>{transfer.businessName || 'a business'}</b> on Stockify AI.
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        {error}
                    </p>
                )}

                <AuthField label="Business" id="own-business">
                    <Building2 className="w-4 h-4 text-slate-400 shrink-0" />
                    <input id="own-business" type="text" value={transfer.businessName || ''} readOnly disabled />
                </AuthField>

                <AuthField label="Email Address" id="own-email">
                    <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                    <input id="own-email" type="email" value={transfer.email} readOnly disabled />
                </AuthField>

                {transfer.hasAccount ? (
                    signedInAsSomeoneElse ? (
                        <>
                            <p className="st-sub">
                                You are signed in as <b>{user.email}</b>. Sign out and sign in with
                                <b> {transfer.email}</b> to accept this transfer.
                            </p>
                            <button className="st-submit" type="button" onClick={handleSwitchAccount}>
                                Switch Account
                            </button>
                        </>
                    ) : signedInAsRecipient ? (
                        <>
                            <p className="st-sub">
                                You are signed in as <b>{user.email}</b>. Confirm to become the Owner of
                                <b> {transfer.businessName || 'this business'}</b>.
                            </p>
                            <button className="st-submit" type="submit" disabled={loading}>
                                {loading ? 'Transferring...' : 'Accept Ownership'}
                            </button>
                        </>
                    ) : (
                        <>
                            <p className="st-sub">
                                An account already exists for this email. Sign in to accept the transfer.
                            </p>
                            <AuthField label="Password" id="own-signin-password">
                                <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                                <input
                                    id="own-signin-password"
                                    type="password"
                                    autoComplete="current-password"
                                    placeholder="Your password"
                                    value={signInPassword}
                                    onChange={e => {
                                        setSignInPassword(e.target.value);
                                        setError('');
                                    }}
                                    required
                                />
                            </AuthField>
                            <button className="st-submit" type="submit" disabled={loading}>
                                {loading ? 'Signing in...' : 'Sign In & Accept'}
                            </button>
                        </>
                    )
                ) : (
                    <>
                        <p className="st-sub">
                            Create your account to accept the ownership transfer. Your email is
                            verified by this secure link.
                        </p>

                        <AuthField label="Full Name" id="own-name">
                            <User className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="own-name"
                                type="text"
                                autoComplete="name"
                                placeholder="Your full name"
                                value={form.fullName}
                                onChange={e => change('fullName', e.target.value)}
                                required
                            />
                        </AuthField>

                        <AuthField label="Phone Number" id="own-phone">
                            <div className="st-country-picker">
                                <button
                                    type="button"
                                    className="st-country-trigger"
                                    onClick={() => setIsCountryOpen(prev => !prev)}
                                    aria-label="Select country"
                                    aria-expanded={isCountryOpen}
                                >
                                    {SelectedCountryFlag && <SelectedCountryFlag className="st-country-flag" />}
                                    <span>+{getCountryCallingCode(selectedCountry)}</span>
                                    <span className="st-country-arrow">▾</span>
                                </button>

                                {isCountryOpen && (
                                    <div className="st-country-menu">
                                        {countries.map(country => {
                                            const Flag = CountryFlags[country.code];

                                            return (
                                                <button
                                                    type="button"
                                                    key={country.code}
                                                    className="st-country-option"
                                                    onClick={() => {
                                                        setSelectedCountry(country.code);
                                                        setForm(prev => ({ ...prev, phone: '' }));
                                                        setError('');
                                                        setIsCountryOpen(false);
                                                    }}
                                                >
                                                    {Flag && <Flag className="st-country-flag" />}
                                                    <span>
                                                        {country.name} (+{country.callingCode})
                                                    </span>
                                                </button>
                                            );
                                        })}
                                    </div>
                                )}
                            </div>

                            <input
                                id="own-phone"
                                type="tel"
                                autoComplete="tel-national"
                                placeholder="Enter phone number"
                                value={form.phone}
                                onChange={e => change('phone', e.target.value)}
                                required
                            />
                        </AuthField>

                        <AuthField label="Password" id="own-password">
                            <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="own-password"
                                type="password"
                                autoComplete="new-password"
                                placeholder="Create a password"
                                value={form.password}
                                onChange={e => change('password', e.target.value)}
                                required
                            />
                        </AuthField>

                        <AuthField label="Confirm Password" id="own-confirm">
                            <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                            <input
                                id="own-confirm"
                                type="password"
                                autoComplete="new-password"
                                placeholder="Confirm your password"
                                value={form.confirmPassword}
                                onChange={e => change('confirmPassword', e.target.value)}
                                required
                            />
                        </AuthField>

                        <button className="st-submit" type="submit" disabled={loading}>
                            {loading ? 'Creating account...' : 'Accept Ownership'}
                        </button>
                    </>
                )}

                <p className="st-alt">
                    <Link to="/login">Back to Sign In</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
