import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Clock, RefreshCw, Search } from 'lucide-react';
import { formatTimezoneLabel, searchTimezones } from '../../utils/timezones';

// Cap rendered rows for the ~400-item list; typing narrows the results.
const MAX_RESULTS = 60;

/**
 * Searchable IANA timezone combobox.
 *
 * The selected value only changes when the user explicitly picks an option
 * (never on blur), so the persisted business timezone can never be silently
 * cleared or replaced. Render-only concerns live here; the pure list/search
 * logic lives in ../../utils/timezones.
 */
export const TimezoneSelect = ({
  id,
  value = '',
  onChange,
  options = [],
  disabled = false,
  loading = false,
  error = '',
  placeholder = 'Search time zones (e.g. Asia/Kolkata, Kolkata, London)'
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [highlighted, setHighlighted] = useState(0);
  const containerRef = useRef(null);

  const visible = useMemo(
    () => searchTimezones(query, options).slice(0, MAX_RESULTS),
    [query, options]
  );

  // Dismiss the dropdown when clicking anywhere outside the control.
  useEffect(() => {
    if (!isOpen) return undefined;

    const handlePointerDown = (event) => {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setIsOpen(false);
        setQuery('');
      }
    };

    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [isOpen]);

  const openList = () => {
    if (disabled || loading) return;
    setHighlighted(0);
    setIsOpen(true);
  };

  const commit = (zone) => {
    onChange(zone);
    setIsOpen(false);
    setQuery('');
  };

  const handleKeyDown = (event) => {
    if (disabled || loading) return;

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!isOpen) {
        setHighlighted(0);
        setIsOpen(true);
        return;
      }
      setHighlighted((current) => Math.min(current + 1, visible.length - 1));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setHighlighted((current) => Math.max(current - 1, 0));
    } else if (event.key === 'Enter') {
      if (isOpen && visible[highlighted]) {
        event.preventDefault();
        commit(visible[highlighted]);
      }
    } else if (event.key === 'Escape') {
      setIsOpen(false);
      setQuery('');
    }
  };

  const inputValue = isOpen ? query : (value || '');

  return (
    <div ref={containerRef} className="relative">
      <div className="relative">
        <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
        <input
          id={id}
          type="text"
          role="combobox"
          aria-expanded={isOpen}
          aria-controls={id ? `${id}-listbox` : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          disabled={disabled || loading}
          value={inputValue}
          placeholder={loading ? 'Loading time zones...' : placeholder}
          onFocus={openList}
          onClick={openList}
          onChange={(event) => {
            setQuery(event.target.value);
            setHighlighted(0);
            setIsOpen(true);
          }}
          onKeyDown={handleKeyDown}
          className={`w-full pl-9 pr-9 py-2 bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none text-slate-900 dark:text-white disabled:opacity-60 disabled:cursor-not-allowed ${
            error
              ? 'border-rose-500'
              : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
          }`}
        />
        {loading ? (
          <RefreshCw className="w-4 h-4 text-slate-400 animate-spin absolute right-3 top-1/2 -translate-y-1/2" />
        ) : (
          <ChevronDown className="w-4 h-4 text-slate-400 absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none" />
        )}
      </div>

      {error && (
        <p className="mt-1 text-[11px] text-rose-500" role="alert">{error}</p>
      )}

      {isOpen && !disabled && !loading && (
        <div
          id={id ? `${id}-listbox` : undefined}
          role="listbox"
          className="absolute z-30 mt-1 w-full max-h-64 overflow-y-auto bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 rounded-xl shadow-lg py-1"
        >
          {visible.length === 0 ? (
            <div className="px-3 py-2 text-[11px] text-slate-400">
              No matching time zones found.
            </div>
          ) : (
            visible.map((zone, index) => {
              const isSelected = zone === value;
              const isHighlighted = index === highlighted;

              return (
                <button
                  key={zone}
                  type="button"
                  role="option"
                  aria-selected={isSelected}
                  onMouseEnter={() => setHighlighted(index)}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => commit(zone)}
                  className={`w-full flex items-center justify-between gap-2 px-3 py-2 text-left text-xs ${
                    isHighlighted
                      ? 'bg-blue-50 dark:bg-blue-950/40'
                      : 'bg-transparent'
                  } ${isSelected ? 'text-blue-700 dark:text-blue-300 font-semibold' : 'text-slate-700 dark:text-slate-200'}`}
                >
                  <span className="flex items-center gap-1.5 min-w-0">
                    <Clock className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    <span className="truncate">{formatTimezoneLabel(zone)}</span>
                  </span>
                  {isSelected && <Check className="w-3.5 h-3.5 shrink-0" />}
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
};
