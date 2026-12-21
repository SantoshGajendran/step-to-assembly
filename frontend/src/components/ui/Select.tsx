import React, { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown } from 'lucide-react';

export interface SelectOptionItem {
  value: string;
  label: React.ReactNode;
  disabled?: boolean;
  groupLabel?: string;
}

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'size' | 'onChange'> {
  selectSize?: 'sm' | 'md';
  onChange?: (e: React.ChangeEvent<HTMLSelectElement>) => void;
}

function parseOptions(children: React.ReactNode, groupLabel?: string): SelectOptionItem[] {
  const items: SelectOptionItem[] = [];
  React.Children.forEach(children, (child) => {
    if (!React.isValidElement(child)) return;
    if (child.type === 'option') {
      const props = child.props as React.OptionHTMLAttributes<HTMLOptionElement>;
      const rawValue = props.value !== undefined ? String(props.value) : String(props.children ?? '');
      items.push({
        value: rawValue,
        label: props.children,
        disabled: Boolean(props.disabled),
        groupLabel,
      });
    } else if (child.type === 'optgroup') {
      const props = child.props as React.OptgroupHTMLAttributes<HTMLOptGroupElement>;
      items.push(...parseOptions(props.children, props.label));
    } else if (child.type === React.Fragment) {
      items.push(...parseOptions((child.props as { children?: React.ReactNode }).children, groupLabel));
    }
  });
  return items;
}

/**
 * Global custom-styled dropdown component with full `<option>` child compatibility,
 * portal-rendered floating menu (never clipped by overflow containers),
 * keyboard navigation, and theme-token styling.
 */
export const Select = React.forwardRef<HTMLButtonElement, SelectProps>(
  (
    {
      selectSize = 'md',
      value,
      defaultValue,
      onChange,
      disabled = false,
      className = '',
      children,
      name,
      id,
      'aria-label': ariaLabel,
      title,
      ...rest
    },
    ref
  ) => {
    const options = useMemo(() => parseOptions(children), [children]);
    const isControlled = value !== undefined;
    const [uncontrolledValue, setUncontrolledValue] = useState<string>(
      defaultValue !== undefined ? String(defaultValue) : options[0]?.value ?? ''
    );
    const currentValue = isControlled ? String(value) : uncontrolledValue;

    const [open, setOpen] = useState(false);
    const [activeIdx, setActiveIdx] = useState(0);
    const [menuPos, setMenuPos] = useState<{
      top: number;
      left: number;
      minWidth: number;
      maxHeight: number;
    } | null>(null);

    const triggerRef = useRef<HTMLButtonElement | null>(null);
    const menuRef = useRef<HTMLDivElement | null>(null);
    const listboxId = useId();

    const selectedIdx = options.findIndex((o) => o.value === currentValue);
    const selectedOption = selectedIdx >= 0 ? options[selectedIdx] : options[0];

    const setMergedRef = (el: HTMLButtonElement | null) => {
      triggerRef.current = el;
      if (typeof ref === 'function') ref(el);
      else if (ref) ref.current = el;
    };

    const updatePosition = () => {
      const btn = triggerRef.current;
      if (!btn) return;
      const rect = btn.getBoundingClientRect();
      const gap = 5;
      const estItemHeight = 32;
      const desiredHeight = Math.min(260, options.length * estItemHeight + 12);
      const spaceBelow = window.innerHeight - rect.bottom - gap - 8;
      const spaceAbove = rect.top - gap - 8;
      const openUp = spaceBelow < Math.min(desiredHeight, 140) && spaceAbove > spaceBelow;
      const maxHeight = Math.max(96, Math.min(260, openUp ? spaceAbove : spaceBelow));
      const actualHeight = Math.min(desiredHeight, maxHeight);
      const minWidth = Math.max(rect.width, 130);
      const maxLeft = window.innerWidth - minWidth - 8;
      const left = Math.max(8, Math.min(rect.left, maxLeft));
      const top = openUp ? Math.max(8, rect.top - gap - actualHeight) : rect.bottom + gap;
      setMenuPos({ top, left, minWidth, maxHeight });
    };

    useLayoutEffect(() => {
      if (!open) return;
      updatePosition();
      setActiveIdx(selectedIdx >= 0 ? selectedIdx : Math.max(0, options.findIndex((o) => !o.disabled)));
    }, [open, selectedIdx, options.length]);

    useEffect(() => {
      if (!open) return;
      const onPointerDown = (e: PointerEvent) => {
        const target = e.target as Node;
        if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
        setOpen(false);
      };
      const onScrollOrResize = (e: Event) => {
        if (menuRef.current && e.target instanceof Node && menuRef.current.contains(e.target)) return;
        setOpen(false);
      };
      document.addEventListener('pointerdown', onPointerDown);
      window.addEventListener('resize', onScrollOrResize);
      window.addEventListener('scroll', onScrollOrResize, true);
      return () => {
        document.removeEventListener('pointerdown', onPointerDown);
        window.removeEventListener('resize', onScrollOrResize);
        window.removeEventListener('scroll', onScrollOrResize, true);
      };
    }, [open]);

    const commitValue = (nextValue: string) => {
      if (!isControlled) setUncontrolledValue(nextValue);
      if (onChange) {
        const syntheticEvent = {
          target: { value: nextValue, name: name ?? '' },
          currentTarget: { value: nextValue, name: name ?? '' },
        } as unknown as React.ChangeEvent<HTMLSelectElement>;
        onChange(syntheticEvent);
      }
      setOpen(false);
      triggerRef.current?.focus();
    };

    const moveActive = (delta: 1 | -1) => {
      if (options.length === 0) return;
      let idx = activeIdx;
      for (let i = 0; i < options.length; i += 1) {
        idx = (idx + delta + options.length) % options.length;
        if (!options[idx].disabled) {
          setActiveIdx(idx);
          break;
        }
      }
    };

    const handleKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
      if (disabled) return;
      if (!open) {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          setOpen(true);
        }
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        moveActive(1);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        moveActive(-1);
      } else if (e.key === 'Home') {
        e.preventDefault();
        const first = options.findIndex((o) => !o.disabled);
        if (first >= 0) setActiveIdx(first);
      } else if (e.key === 'End') {
        e.preventDefault();
        for (let i = options.length - 1; i >= 0; i -= 1) {
          if (!options[i].disabled) {
            setActiveIdx(i);
            break;
          }
        }
      } else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        const opt = options[activeIdx];
        if (opt && !opt.disabled) commitValue(opt.value);
      } else if (e.key === 'Tab') {
        setOpen(false);
      }
    };

    const dataTestId = (rest as Record<string, unknown>)['data-testid'] as string | undefined;

    return (
      <>
        <button
          ref={setMergedRef}
          id={id}
          type="button"
          role="combobox"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? listboxId : undefined}
          aria-label={ariaLabel}
          data-testid={dataTestId}
          title={title}
          disabled={disabled}
          onClick={() => setOpen((v) => !v)}
          onKeyDown={handleKeyDown}
          className={`ui-select-trigger ${selectSize === 'sm' ? 'is-sm' : ''} ${open ? 'is-open' : ''} ${className}`.trim()}
        >
          <span className="ui-select-label">{selectedOption?.label ?? ''}</span>
          <ChevronDown
            size={selectSize === 'sm' ? 13 : 14}
            className="ui-select-chevron"
            aria-hidden="true"
          />
        </button>

        {open &&
          menuPos &&
          typeof document !== 'undefined' &&
          createPortal(
            <div
              ref={menuRef}
              id={listboxId}
              role="listbox"
              aria-label={ariaLabel}
              className="ui-select-popover"
              style={{
                top: menuPos.top,
                left: menuPos.left,
                minWidth: menuPos.minWidth,
                maxHeight: menuPos.maxHeight,
              }}
            >
              {options.map((opt, idx) => {
                const isSelected = opt.value === currentValue;
                const isActive = idx === activeIdx;
                const showGroupHeader =
                  Boolean(opt.groupLabel) && opt.groupLabel !== options[idx - 1]?.groupLabel;
                return (
                  <React.Fragment key={`${opt.value}-${idx}`}>
                    {showGroupHeader && (
                      <div className="ui-select-group-label" role="presentation">
                        {opt.groupLabel}
                      </div>
                    )}
                    <button
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      disabled={opt.disabled}
                      onMouseEnter={() => !opt.disabled && setActiveIdx(idx)}
                      onClick={() => !opt.disabled && commitValue(opt.value)}
                      className={`ui-select-option ${isSelected ? 'is-selected' : ''} ${isActive ? 'is-active' : ''}`.trim()}
                    >
                      <span className="truncate">{opt.label}</span>
                      {isSelected && (
                        <Check size={13} className="ui-select-check" aria-hidden="true" />
                      )}
                    </button>
                  </React.Fragment>
                );
              })}
            </div>,
            document.body
          )}
      </>
    );
  }
);

Select.displayName = 'Select';
