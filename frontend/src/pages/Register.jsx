
import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
    Eye, EyeOff, Lock, Mail, User, Phone, Store, Building2
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import {
    AuthLayout,
    AuthBrand,
    AuthField
} from '../components/auth/AuthLayout';
import {
    getCountryCallingCode
} from 'libphonenumber-js/max';
import * as CountryFlags from 'country-flag-icons/react/3x2';
import {
    COUNTRY_OPTIONS,
    validatePhoneWithCountry
} from '../components/common/PhoneCountryInput';
import { getDeviceTimezone } from '../utils/formatters';




export const Register = () => {
    const { register } = useAuth();
    const navigate = useNavigate();


    const countries = COUNTRY_OPTIONS;




    const [form, setForm] = useState({
        fullName: '',
        email: '',
        phone: '',
        businessName: '',
        businessType: '',
        password: '',
        confirmPassword: ''
    });

    const businessTypes = [
        'Grocery Store',
        'Supermarket',
        'General Store',
        'Retail Shop',
        'Electronics Store',
        'Pharmacy / Medical',
        'Restaurant / Cafe',
        'Bakery',
        'Other'
    ];

    const [selectedCountry, setSelectedCountry] = useState('IN');
    const [isCountryOpen, setIsCountryOpen] = useState(false);
    const SelectedCountryFlag = CountryFlags[selectedCountry];
    const [showPassword, setShowPassword] = useState(false);
    const [showConfirmPassword, setShowConfirmPassword] = useState(false);
    const [loading, setLoading] = useState(false);
    const [passwordError, setPasswordError] = useState('');
    const [passwordErrorType, setPasswordErrorType] = useState('');
    const [formError, setFormError] = useState('');

    const change = (key, value) => {
        setForm(prev => ({ ...prev, [key]: value }));
        setPasswordError('');
        setPasswordErrorType('');
        setFormError('');
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        setPasswordError('');
        setPasswordErrorType('');
        setFormError('');



        const phoneValidation = validatePhoneWithCountry(
            form.phone,
            selectedCountry
        );

        if (!phoneValidation.isValid) {
            setFormError(phoneValidation.error);
            return;
        }





        if (form.password !== form.confirmPassword) {
            setPasswordErrorType('mismatch');
            setPasswordError('Passwords do not match.');
            return;
        }

        if (
            form.password.length < 8 ||
            !/[A-Z]/.test(form.password) ||
            !/[a-z]/.test(form.password) ||
            !/[0-9]/.test(form.password) ||
            !/[^A-Za-z0-9\s]/.test(form.password)
        ) {

            setPasswordErrorType('invalid');
            setPasswordError(
                'Password must contain at least 8 characters, one uppercase letter, one lowercase letter, one number and one special symbol (e.g. @, #, $).'
            );
            return;
        }

        setLoading(true);

        try {
            const response = await register({
                ...form,
                phone: phoneValidation.e164,
                // The phone number's calling code identifies the country, but a
                // country can span several timezones — the device timezone is
                // the accurate signal, with a country default as the fallback.
                timezone: getDeviceTimezone()
            });
            const email = response.email || form.email;

            navigate('/verify-email', {
                replace: true,
                state: { email }
            });
        } catch (err) {
            const detail = err.response?.data?.detail;
            setFormError(
                typeof detail === 'string'
                    ? detail
                    : 'Registration failed. Please check your details and try again.'
            );
        } finally {
            setLoading(false);
        }
    };

    return (
        <AuthLayout>
            <form className="st-form st-register-form" onSubmit={handleSubmit}>
                <AuthBrand />

                <h2>Create Account</h2>
                <p className="st-sub">
                    Get started with smarter retail inventory management.
                </p>

                {formError && (
                    <p className="st-message st-error" role="alert">
                        <span className="st-error-icon" aria-hidden="true">!</span>
                        <span>{formError}</span>
                    </p>
                )}

                <AuthField label="Full Name" id="register-name">
                    <User className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="register-name"
                        type="text"
                        autoComplete="name"
                        placeholder="Enter your full name"
                        value={form.fullName}
                        onChange={e => change('fullName', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Email Address" id="register-email">
                    <Mail className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="register-email"
                        type="email"
                        autoComplete="email"
                        placeholder="you@yourstore.com"
                        value={form.email}
                        onChange={e => change('email', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Phone Number" id="register-phone">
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
                                                setFormError('');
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
                        id="register-phone"
                        type="tel"
                        autoComplete="tel-national"
                        placeholder="Enter phone number"
                        value={form.phone}
                        onChange={e => change('phone', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Business Name" id="register-business-name">
                    <Store className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="register-business-name"
                        type="text"
                        autoComplete="organization"
                        placeholder="Enter your business name"
                        value={form.businessName}
                        onChange={e => change('businessName', e.target.value)}
                        required
                    />
                </AuthField>

                <AuthField label="Business Type" id="register-business-type">
                    <Building2 className="w-4 h-4 text-slate-400 shrink-0" />
                    <select
                        id="register-business-type"
                        value={form.businessType}
                        onChange={e => change('businessType', e.target.value)}
                        required
                    >
                        <option value="" disabled>Select your business type</option>
                        {businessTypes.map(type => (
                            <option key={type} value={type}>{type}</option>
                        ))}
                    </select>
                </AuthField>

                <AuthField
                    label="Password"
                    id="register-password"
                    invalid={passwordErrorType === 'invalid'}
                >
                    <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="register-password"
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="new-password"
                        placeholder="Create a password"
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
                        {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                </AuthField>

                <AuthField
                    label="Confirm Password"
                    id="register-confirm-password"
                    invalid={passwordErrorType === 'mismatch'}
                    message={passwordError}
                >
                    <Lock className="w-4 h-4 text-slate-400 shrink-0" />
                    <input
                        id="register-confirm-password"
                        type={showConfirmPassword ? 'text' : 'password'}
                        autoComplete="new-password"
                        placeholder="Confirm your password"
                        value={form.confirmPassword}
                        onChange={e => change('confirmPassword', e.target.value)}
                        required
                    />
                    <button
                        type="button"
                        className="st-eye"
                        onClick={() => setShowConfirmPassword(prev => !prev)}
                        aria-label={showConfirmPassword ? 'Hide password' : 'Show password'}
                    >
                        {showConfirmPassword
                            ? <EyeOff className="w-4 h-4" />
                            : <Eye className="w-4 h-4" />}
                    </button>
                </AuthField>

                <button className="st-submit" type="submit" disabled={loading}>
                    {loading ? 'Creating Account...' : 'Create Account'}
                </button>

                <p className="st-alt">
                    Already have an account? <Link to="/login">Sign In</Link>
                </p>
            </form>
        </AuthLayout>
    );
};
