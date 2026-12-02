
import React, { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { Mail, User, ShieldCheck, Lock, Building2 } from 'lucide-react';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';
import { invitationService } from '../services/api';
import {
    getCountries,
    getCountryCallingCode,
    parsePhoneNumberFromString
} from 'libphonenumber-js/max';
import * as CountryFlags from 'country-flag-icons/react/3x2';

export const AcceptInvitation = () => {
    const [searchParams] = useSearchParams();
    const navigate = useNavigate();
    const token = searchParams.get('token') || '';

    const countryNames = new Intl.DisplayNames(['en'], { type: 'region' });

    const countries = getCountries()
        .map(country => ({
            code: country,
            name: countryNames.of(country),
            callingCode: getCountryCallingCode(country)
        }))
        .sort((a, b) => a.name.localeCompare(b.name));

    const [invitation, setInvitation] = useState(null);
    const [checking, setChecking] = useState(true);
    const [checkError, setCheckError] = useState('');

    const [form, setForm] = useState({
        fullName: '',
        phone: '',
        password: '',
        confirmPassword: ''
    });
    const [selectedCountry, setSelectedCountry] = useState('IN');
    const [isCountryOpen, setIsCountryOpen] = useState(false);
    const SelectedCountryFlag = CountryFlags[selectedCountry];
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');

    useEffect(() => {
        let isMounted = true;

        const verifyToken = async () => {
            if (!token) {
                setCheckError('This invitation link is missing its token.');
                setChecking(false);
                return;
            }

            try {
                const response = await invitationService.verify(token);

                if (isMounted) {
                    setInvitation(response.data);
                }
            } catch (err) {
                const detail = err.response?.data?.detail;

                if (isMounted) {
                    setCheckError(
                        typeof detail === 'string'
                            ? detail
                            : 'This invitation is invalid, expired or has already been used.'
                    );
                }
            } finally {
                if (isMounted) setChecking(false);
            }
        };

        verifyToken();

        return () => {
            isMounted = false;
        };
    }, [token]);

    const change = (key, value) => {
        setForm(prev => ({ ...prev, [key]: value }));
        setError('');
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setError('');

        if (form.password !== form.confirmPassword) {
            setError('Passwords do not match.');
            return;
        }

        const phoneNumber = parsePhoneNumberFromString(
            form.phone,
            selectedCountry
        );

        if (
            !phoneNumber ||
            !phoneNumber.isValid() ||
            phoneNumber.country !== selectedCountry
        ) {
            setError('Please enter a valid phone number for the selected country.');
            return;
        }

        setLoading(true);

        try {
            await invitationService.accept({
                token,
                fullName: form.fullName.trim(),
                phone: phoneNumber.number,
                password: form.password,
                confirmPassword: form.confirmPassword
            });

            navigate('/login', {
                replace: true,
                state: { email: invitation?.email, invited: true }
            });
        } catch (err) {
            const detail = err.response?.data?.detail;
            setError(
                typeof detail === 'string'
                    ? detail
                    : 'Unable to accept the invitation. Please try again.'
            );
        } finally {
            setLoading(false);
        }
    };

    if (checking) {
        return (
            <AuthLayout>
                <div className="st-form">
                    <AuthBrand />
                    <h2>Checking Invitation</h2>
                    <p className="st-sub">Please wait while we validate your invitation link.</p>
                </div>
            </AuthLayout>
        );
    }

    if (checkError) {
        return (
            <AuthLayout>
                <div className="st-form">
                    <AuthBrand />
                    <h2>Invitation Unavailable</h2>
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

    return (
        <AuthLayout>
            <form className="st-form" onSubmit={handleSubmit}>
                <AuthBrand />

                <div className="flex items-center justify-center mb-4">
                    <div className="w-14 h-14 rounded-2xl bg-emerald-50 flex items-center justify-center">
                        <ShieldCheck className="w-7 h-7 text-emerald-600" />
                    </div>
                </div>

                <h2>Join {invitation.businessName || 'your team'}</h2>
                <p className="st-sub">
                    You have been invited as <b>{invitation.role}</b>. Create your account to get started.
                </p>

                {error && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        {error}
                    </p>
                )}

                <AuthField label="Business" id="invite-business">
                    <Building2 className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="invite-business"
                        type="text"
                        value={invitation.businessName || ''}
                        readOnly
                        disabled
                    />
                </AuthField>

                <AuthField label="Email Address" id="invite-email">
                    <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="invite-email"
                        type="email"
                        value={invitation.email}
                        readOnly
                        disabled
                    />
                </AuthField>

                <AuthField label="Full Name" id="invite-name">
                    <User className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="invite-name"
                        type="text"
                        autoComplete="name"
                        placeholder="Your full name"
                        value={form.fullName}
                        onChange={e => change('fullName', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Phone Number" id="invite-phone">
                    <div className="st-country-picker">
                        <button
                            type="button"
                            className="st-country-trigger"
                            onClick={() => setIsCountryOpen(prev => !prev)}
                            aria-label="Select country"
                            aria-expanded={isCountryOpen}
                        >
                            {SelectedCountryFlag && (
                                <SelectedCountryFlag className="st-country-flag" />
                            )}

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
                                            {Flag && (
                                                <Flag className="st-country-flag" />
                                            )}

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
                        id="invite-phone"
                        type="tel"
                        autoComplete="tel-national"
                        placeholder="Enter phone number"
                        value={form.phone}
                        onChange={e => change('phone', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Password" id="invite-password">
                    <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="invite-password"
                        type="password"
                        autoComplete="new-password"
                        placeholder="Create a password"
                        value={form.password}
                        onChange={e => change('password', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Confirm Password" id="invite-confirm">
                    <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="invite-confirm"
                        type="password"
                        autoComplete="new-password"
                        placeholder="Confirm your password"
                        value={form.confirmPassword}
                        onChange={e => change('confirmPassword', e.target.value)}
                        required
                    />
                </AuthField>

                <button className="st-submit" type="submit" disabled={loading}>
                    {loading ? 'Creating account...' : 'Accept Invitation'}
                </button>

                <p className="st-alt">
                    Already have an account? <Link to="/login">Sign In</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
