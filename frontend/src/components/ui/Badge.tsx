import React from 'react';

export type BadgeTone = 'neutral' | 'info' | 'warning' | 'success' | 'danger';

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
}

const TONE_CLASSES: Record<BadgeTone, string> = {
  neutral: 'ui-badge-neutral',
  info: 'ui-badge-info',
  warning: 'ui-badge-warning',
  success: 'ui-badge-success',
  danger: 'ui-badge-danger',
};

/**
 * Shared global status and metadata badge using application theme tokens.
 */
export const Badge: React.FC<BadgeProps> = ({
  tone = 'neutral',
  className = '',
  children,
  ...rest
}) => (
  <span className={`ui-badge ${TONE_CLASSES[tone]} ${className}`.trim()} {...rest}>
    {children}
  </span>
);
