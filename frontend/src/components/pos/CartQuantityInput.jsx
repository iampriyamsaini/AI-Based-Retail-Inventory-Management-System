import React, { useState, useEffect } from 'react';

// Editable cart quantity field. Keeps the +/- controls and lets the cashier
// type a quantity directly; invalid values are rejected with a message and
// stock limits are enforced and displayed in the cart + checkout gate.
// Shared by the POS Register and the Cart page so both use the same control.
export const CartQuantityInput = ({ quantity, hasStockError, onCommit }) => {
  const [text, setText] = useState(String(quantity));
  const [error, setError] = useState('');

  useEffect(() => {
    setText(String(quantity));
    setError('');
  }, [quantity]);

  const commit = (raw) => {
    const trimmed = String(raw).trim();
    const parsed = Number(trimmed);

    if (!/^[0-9]+$/.test(trimmed) || !Number.isInteger(parsed) || parsed <= 0) {
      setError('Enter a whole number greater than 0');
      setText(String(quantity));
      return;
    }

    setError('');
    onCommit(parsed);
  };

  return (
    <div className="flex flex-col items-center">
      <input
        type="text"
        inputMode="numeric"
        aria-label="Quantity"
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={(e) => commit(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            commit(e.currentTarget.value);
            e.currentTarget.blur();
          }
        }}
        className={`w-14 px-1 py-0.5 text-center text-xs font-bold bg-white dark:bg-slate-900 text-slate-900 dark:text-white rounded border focus:outline-none ${
          error || hasStockError
            ? 'border-rose-500 text-rose-600 dark:text-rose-400'
            : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
        }`}
      />
      {error && (
        <span className="text-[9px] text-rose-500 mt-0.5 text-center leading-tight max-w-[72px]">
          {error}
        </span>
      )}
    </div>
  );
};
