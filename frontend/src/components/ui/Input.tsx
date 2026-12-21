import React from 'react';
import { X } from 'lucide-react';

export interface InputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size'> {
  leftIcon?: React.ReactNode;
  onClear?: () => void;
  clearLabel?: string;
  containerClassName?: string;
}

/**
 * Shared global text input with optional leading icon and clear button,
 * styled with application theme tokens.
 */
export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  (
    {
      leftIcon,
      onClear,
      clearLabel = 'Clear',
      value,
      className = '',
      containerClassName = '',
      type = 'text',
      ...rest
    },
    ref
  ) => {
    const showClear = Boolean(onClear && value !== undefined && String(value).length > 0);
    return (
      <div className={`ui-input-wrap ${containerClassName}`.trim()}>
        {leftIcon && (
          <span className="ui-input-icon" aria-hidden="true">
            {leftIcon}
          </span>
        )}
        <input
          ref={ref}
          type={type}
          value={value}
          className={`ui-input ${leftIcon ? 'has-left-icon' : ''} ${showClear ? 'has-clear' : ''} ${className}`.trim()}
          {...rest}
        />
        {showClear && (
          <button
            type="button"
            onClick={onClear}
            aria-label={clearLabel}
            title={clearLabel}
            className="ui-input-clear"
          >
            <X size={13} />
          </button>
        )}
      </div>
    );
  }
);

Input.displayName = 'Input';
