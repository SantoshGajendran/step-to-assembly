import React, { useEffect, useRef, useState } from 'react';

export interface DropdownMenuProps {
  trigger: React.ReactNode;
  triggerClassName?: string;
  triggerTitle?: string;
  triggerAriaLabel?: string;
  menuClassName?: string;
  containerClassName?: string;
  align?: 'left' | 'right';
  children: (helpers: { close: () => void }) => React.ReactNode;
}

/**
 * Controlled dropdown menu with click-outside dismissal, Escape key handling,
 * and proper `aria-expanded` / `role="menu"` semantics.
 */
export const DropdownMenu: React.FC<DropdownMenuProps> = ({
  trigger,
  triggerClassName = 'px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700',
  triggerTitle,
  triggerAriaLabel,
  menuClassName = 'mt-1.5 min-w-[200px] bg-white rounded-lg border border-slate-200 shadow-lg py-1 z-40',
  containerClassName = 'relative',
  align = 'right',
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

  return (
    <div ref={rootRef} className={containerClassName}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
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
          className={`absolute ${align === 'left' ? 'left-0' : 'right-0'} ${menuClassName}`}
        >
          {children({ close })}
        </div>
      )}
    </div>
  );
};
