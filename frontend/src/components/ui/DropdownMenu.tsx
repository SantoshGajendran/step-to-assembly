import React, { useEffect, useRef, useState } from 'react';

export interface DropdownMenuProps {
  trigger: React.ReactNode;
  triggerClassName?: string;
  triggerTitle?: string;
  triggerAriaLabel?: string;
  menuClassName?: string;
  containerClassName?: string;
  align?: 'left' | 'right';
  direction?: 'down' | 'up';
  children: (helpers: { close: () => void }) => React.ReactNode;
}

export interface DropdownMenuItemProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  icon?: React.ReactNode;
  danger?: boolean;
}

/**
 * Controlled dropdown menu with click-outside dismissal, Escape key handling,
 * theme-consistent styling, and proper `aria-expanded` / `role="menu"` semantics.
 */
export const DropdownMenu: React.FC<DropdownMenuProps> = ({
  trigger,
  triggerClassName = 'ui-btn ui-btn-secondary ui-btn-sm',
  triggerTitle,
  triggerAriaLabel,
  menuClassName = '',
  containerClassName = 'relative',
  align = 'right',
  direction = 'down',
  children,
}) => {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: PointerEvent) => {
      if (rootRef.current && e.target instanceof Node && !rootRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const close = () => setOpen(false);

  const alignClass = align === 'left' ? 'left-0' : 'right-0';
  const dirClass = direction === 'up' ? 'bottom-full mb-1.5' : 'top-full mt-1.5';

  return (
    <div ref={rootRef} className={containerClassName}>
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((v) => !v);
        }}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={triggerAriaLabel}
        title={triggerTitle}
        className={triggerClassName}
      >
        {trigger}
      </button>
      {open && (
        <div
          role="menu"
          className={`ui-dropdown-menu absolute ${alignClass} ${dirClass} ${menuClassName}`.trim()}
          onClick={(e) => e.stopPropagation()}
        >
          {children({ close })}
        </div>
      )}
    </div>
  );
};

/**
 * Shared dropdown menu item styled with global theme tokens.
 */
export const DropdownMenuItem: React.FC<DropdownMenuItemProps> = ({
  icon,
  danger = false,
  className = '',
  type = 'button',
  children,
  ...rest
}) => (
  <button
    type={type}
    role="menuitem"
    className={`ui-dropdown-item ${danger ? 'is-danger' : ''} ${className}`.trim()}
    {...rest}
  >
    {icon && <span className="shrink-0" aria-hidden="true">{icon}</span>}
    <span>{children}</span>
  </button>
);
