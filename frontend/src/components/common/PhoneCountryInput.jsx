import React, { useState, useRef, useEffect, useMemo } from 'react';
import {
  getCountries,
  getCountryCallingCode,
  parsePhoneNumberFromString
} from 'libphonenumber-js/max';
import * as CountryFlags from 'country-flag-icons/react/3x2';
import { ChevronDown } from 'lucide-react';

const regionNames = new Intl.DisplayNames(['en'], { type: 'region' });

export const COUNTRY_OPTIONS = getCountries()
  .map((country) => ({
    code: country,
    name: regionNames.of(country) || country,
    callingCode: getCountryCallingCode(country)
  }))
  .sort((a, b) => a.name.localeCompare(b.name));

/**
 * Validate a phone number against a selected ISO country code using the same
 * libphonenumber-js rules as the Register page.
 */
export const validatePhoneWithCountry = (rawPhone, countryCode = 'IN') => {
  const trimmed = String(rawPhone || '').trim();

  if (!trimmed) {
    return {
      isValid: false,
      e164: '',
      error: 'Phone number is required'
    };
  }

  const parsed = parsePhoneNumberFromString(trimmed, countryCode);

  if (!parsed || !parsed.isValid() || parsed.country !== countryCode) {
    return {
      isValid: false,
      e164: '',
      error: 'Please enter a valid phone number for the selected country.'
    };
  }

  return {
    isValid: true,
    e164: parsed.number,
    error: ''
  };
};

export const PhoneCountryInput = ({
  value,
  onChange,
  countryCode = 'IN',
  onCountryChange,
  placeholder = 'Enter phone number',
  hasError = false,
  id,
  disabled = false
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [countrySearch, setCountrySearch] = useState('');
  const containerRef = useRef(null);

  const SelectedFlag = CountryFlags[countryCode];
  const callingCode = getCountryCallingCode(countryCode || 'IN');

  useEffect(() => {
    const handleOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const filteredCountries = useMemo(() => {
    const q = countrySearch.trim().toLowerCase();
    if (!q) return COUNTRY_OPTIONS;
    return COUNTRY_OPTIONS.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        c.code.toLowerCase().includes(q) ||
        `+${c.callingCode}`.includes(q)
    );
  }, [countrySearch]);

  return (
    <div
      ref={containerRef}
      className={`relative flex items-center bg-slate-50 dark:bg-slate-800 border rounded-xl transition-colors ${
        hasError
          ? 'border-rose-500 focus-within:border-rose-500'
          : 'border-slate-200 dark:border-slate-700 focus-within:border-blue-500'
      }`}
    >
      <button
        type="button"
        disabled={disabled}
        onClick={() => {
          setIsOpen((prev) => !prev);
          setCountrySearch('');
        }}
        aria-label="Select country code"
        aria-expanded={isOpen}
        className="flex items-center gap-1.5 pl-2.5 pr-2 py-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200 border-r border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-700/60 rounded-l-xl shrink-0"
      >
        {SelectedFlag && <SelectedFlag className="w-4 h-3 rounded-[2px] shrink-0" />}
        <span>+{callingCode}</span>
        <ChevronDown className="w-3 h-3 text-slate-400" />
      </button>

      <input
        id={id}
        type="tel"
        disabled={disabled}
        autoComplete="tel-national"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full px-2.5 py-1.5 bg-transparent text-xs text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none"
      />

      {isOpen && (
        <div className="absolute left-0 top-full mt-1.5 w-64 bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl shadow-xl z-50 overflow-hidden">
          <div className="p-2 border-b border-slate-100 dark:border-slate-800">
            <input
              type="text"
              value={countrySearch}
              onChange={(e) => setCountrySearch(e.target.value)}
              placeholder="Search country or +code..."
              autoFocus
              className="w-full px-2.5 py-1.5 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:border-blue-500"
            />
          </div>
          <div className="max-h-52 overflow-y-auto py-1">
            {filteredCountries.length === 0 ? (
              <div className="px-3 py-3 text-center text-[11px] text-slate-400">
                No matching countries
              </div>
            ) : (
              filteredCountries.map((country) => {
                const Flag = CountryFlags[country.code];
                const isSelected = country.code === countryCode;
                return (
                  <button
                    key={country.code}
                    type="button"
                    onClick={() => {
                      onCountryChange(country.code);
                      setIsOpen(false);
                    }}
                    className={`w-full flex items-center gap-2 px-3 py-1.5 text-left text-xs transition-colors ${
                      isSelected
                        ? 'bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 font-semibold'
                        : 'text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800'
                    }`}
                  >
                    {Flag && <Flag className="w-4 h-3 rounded-[2px] shrink-0" />}
                    <span className="flex-1 truncate">{country.name}</span>
                    <span className="text-[11px] text-slate-400 shrink-0">
                      +{country.callingCode}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
};
